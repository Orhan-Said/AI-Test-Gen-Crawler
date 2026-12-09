# pylint: disable=protected-access,use-implicit-booleaness-not-comparison
import asyncio
from types import SimpleNamespace

import pytest

from config import CrawlConfig
from crawler import (
    Crawl4AIFetcher,
    FetchResult,
    RobotsPolicy,
    _small_page_flagged_as_blocked,
    crawl_website,
    extract_links,
    normalize_url,
    url_allowed,
)
from tests.conftest import AllowAll, DictFetcher, page

BASE = "http://site.test:8080"


def run_crawl(site_graph, robots=None, **config):
    fetcher = DictFetcher(site_graph)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    cfg = CrawlConfig(delay_seconds=0, **config)
    pages, skipped = asyncio.run(crawl_website(f"{BASE}/", cfg, fetcher=fetcher,
                                               robots=robots or AllowAll(), sleep=fake_sleep))
    return [p.url for p in pages], dict(skipped), fetcher, sleeps


def test_normalize_url_keeps_port_and_drops_fragment_and_default_port():
    assert normalize_url("HTTP://Example.COM:80/a#x") == "http://example.com/a"
    assert normalize_url("https://example.com:443") == "https://example.com/"
    assert normalize_url("http://127.0.0.1:8765/about/") == "http://127.0.0.1:8765/about/"
    assert normalize_url("mailto:a@b.c") is None


def test_extract_links_resolves_relative_links_on_a_host_port_site():
    html = '<a href="/about/">A</a><a href="team/">T</a><a href="https://x.org/">X</a>' \
           '<a href="mailto:a@b.c">M</a><a href="/about/#top">dup</a>'
    links = extract_links(html, "http://127.0.0.1:8765/about/")
    assert links == ["http://127.0.0.1:8765/about/", "http://127.0.0.1:8765/about/team/",
                     "https://x.org/"]


def test_same_host_rule_compares_port_too():
    cfg = CrawlConfig()
    start = "http://127.0.0.1:8765/"
    assert url_allowed("http://127.0.0.1:8765/a/", start, cfg)
    assert not url_allowed("http://127.0.0.1:9999/a/", start, cfg)
    assert not url_allowed("https://127.0.0.1:8765/a/", start, cfg)
    assert url_allowed("http://other.test/", start, CrawlConfig(same_host=False))


def test_default_crawl_follows_same_host_links_up_to_depth_two(site_graph):
    urls, skipped, _, _ = run_crawl(site_graph)
    assert urls == [f"{BASE}/", f"{BASE}/a/", f"{BASE}/b/", f"{BASE}/a/deep/",
                    f"{BASE}/admin/", f"{BASE}/b/?q=1"]
    assert skipped["https://other.test/x"] == "outside host or URL patterns"
    assert skipped[f"{BASE}/a/deep/deeper/"] == "deeper than max depth 2"


def test_max_depth_zero_crawls_only_the_start_page(site_graph):
    urls, skipped, _, _ = run_crawl(site_graph, max_depth=0)
    assert urls == [f"{BASE}/"]
    assert skipped[f"{BASE}/a/"] == "deeper than max depth 0"


def test_max_pages_stops_the_crawl(site_graph):
    urls, skipped, fetcher, _ = run_crawl(site_graph, max_pages=2)
    assert urls == [f"{BASE}/", f"{BASE}/a/"]
    assert len(fetcher.fetched) == 2
    assert skipped[f"{BASE}/b/"] == "page limit 2 reached"


def test_delay_is_applied_between_requests_not_before_the_first(site_graph):
    fetcher = DictFetcher(site_graph)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    cfg = CrawlConfig(delay_seconds=1.5, max_pages=3)
    asyncio.run(crawl_website(f"{BASE}/", cfg, fetcher=fetcher, robots=AllowAll(),
                              sleep=fake_sleep))
    assert sleeps == [1.5, 1.5]


def test_include_and_exclude_patterns(site_graph):
    urls, _, _, _ = run_crawl(site_graph, include_patterns=(r"/a/",))
    assert urls == [f"{BASE}/", f"{BASE}/a/", f"{BASE}/a/deep/"]
    urls, skipped, _, _ = run_crawl(site_graph, exclude_patterns=(r"/admin/", r"\?"))
    assert f"{BASE}/admin/" not in urls and f"{BASE}/b/?q=1" not in urls
    assert skipped[f"{BASE}/admin/"] == "outside host or URL patterns"


def test_invalid_pattern_is_rejected_when_the_config_is_built():
    with pytest.raises(Exception):
        CrawlConfig(include_patterns=("(",))


def test_robots_txt_disallow_and_crawl_delay(site_graph):
    robots_body = "User-agent: *\nDisallow: /b/\nCrawl-delay: 3\n"
    policy = RobotsPolicy("TestBot", opener=lambda url: (200, robots_body))
    fetcher = DictFetcher(site_graph)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    pages, skipped = asyncio.run(crawl_website(
        f"{BASE}/", CrawlConfig(delay_seconds=0.5, max_pages=3), fetcher=fetcher,
        robots=policy, sleep=fake_sleep))
    assert [p.url for p in pages] == [f"{BASE}/", f"{BASE}/a/", f"{BASE}/a/deep/"]
    assert (f"{BASE}/b/", "disallowed by robots.txt") in skipped
    assert f"{BASE}/b/" not in fetcher.fetched
    assert sleeps == [3, 3]


def test_robots_status_codes_follow_rfc_9309():
    assert RobotsPolicy("Bot", opener=lambda u: (404, "")).can_fetch("http://x.test/a")
    assert not RobotsPolicy("Bot", opener=lambda u: (503, "")).can_fetch("http://x.test/a")
    assert not RobotsPolicy("Bot", opener=lambda u: (None, "")).can_fetch("http://x.test/a")


def test_fetch_failure_is_reported_and_the_crawl_continues():
    graph = {f"{BASE}/": page("Home", "/missing/", "/ok/"), f"{BASE}/ok/": page("OK")}
    urls, skipped, _, _ = run_crawl(graph)
    assert urls == [f"{BASE}/", f"{BASE}/ok/"]
    assert skipped[f"{BASE}/missing/"] == "fetch failed: 404"


class MemoryStore:
    def __init__(self, rows=None):
        self.rows = dict(rows or {})
        self.saved = []

    def is_crawled(self, url):
        return url in self.rows

    def get_page(self, url):
        return self.rows.get(url)

    def save_page(self, url, html, title, run_id):
        self.saved.append(url)
        self.rows[url] = {"url": url, "html": html, "title": title, "origin_id": run_id}


def test_pages_are_saved_and_reused_when_asked(site_graph):
    store = MemoryStore()
    fetcher = DictFetcher(site_graph)
    asyncio.run(crawl_website(f"{BASE}/", CrawlConfig(delay_seconds=0, max_depth=1),
                              storage=store, run_id="r1", fetcher=fetcher, robots=AllowAll()))
    assert store.saved == [f"{BASE}/", f"{BASE}/a/", f"{BASE}/b/"]

    second = DictFetcher(site_graph)
    pages, _ = asyncio.run(crawl_website(
        f"{BASE}/", CrawlConfig(delay_seconds=0, max_depth=1, reuse_stored_pages=True),
        storage=store, run_id="r2", fetcher=second, robots=AllowAll()))
    assert second.fetched == []
    assert [p.url for p in pages] == [f"{BASE}/", f"{BASE}/a/", f"{BASE}/b/"]


def test_config_from_env_and_overrides(monkeypatch):
    monkeypatch.setenv("CRAWL_MAX_DEPTH", "4")
    monkeypatch.setenv("CRAWL_MAX_PAGES", "7")
    monkeypatch.setenv("CRAWL_DELAY_SECONDS", "0.25")
    monkeypatch.setenv("CRAWL_EXCLUDE", r"/logout, \.pdf$")
    monkeypatch.setenv("CRAWL_HEADLESS", "false")
    cfg = CrawlConfig.from_env(max_pages=3)
    assert (cfg.max_depth, cfg.max_pages, cfg.delay_seconds) == (4, 3, 0.25)
    assert cfg.exclude_patterns == ("/logout", r"\.pdf$")
    assert cfg.headless is False


def test_browser_is_headless_by_default_and_headed_on_request():
    assert Crawl4AIFetcher(CrawlConfig())._browser_config.headless is True
    assert Crawl4AIFetcher(CrawlConfig(headless=False))._browser_config.headless is False


class RedirectingFetcher(DictFetcher):
    """/old/ redirects to /new/ on the same host, /away/ to another host."""

    async def fetch(self, url):
        result = await super().fetch(url)
        final = {f"{BASE}/old": f"{BASE}/new/", f"{BASE}/away/": "http://elsewhere.test/"}
        return FetchResult(html=result.html, title=result.title, final_url=final.get(url, url))


def test_links_resolve_against_the_redirected_url_and_other_hosts_are_dropped():
    graph = {f"{BASE}/": page("Home", "/old", "/away/"),
             f"{BASE}/old": page("New", "child/"), f"{BASE}/away/": page("Away"),
             f"{BASE}/new/child/": page("Child")}
    fetcher = RedirectingFetcher(graph)
    pages, skipped = asyncio.run(crawl_website(f"{BASE}/", CrawlConfig(delay_seconds=0),
                                               fetcher=fetcher, robots=AllowAll()))
    assert [p.url for p in pages] == [f"{BASE}/", f"{BASE}/old", f"{BASE}/new/child/"]
    assert (f"{BASE}/away/", "redirected to another host: http://elsewhere.test/") in skipped


def crawl4ai_result(status, message, html="<html><body>Team</body></html>"):
    return SimpleNamespace(url="http://x.test/", status_code=status, error_message=message,
                           html=html)


@pytest.mark.parametrize("status, message, html, kept", [
    (200, "Blocked by anti-bot protection: Structural: minimal_text", "<body>x</body>", True),
    (403, "Blocked by anti-bot protection: Tier 1: captcha", "<body>x</body>", False),
    (200, "Blocked by anti-bot protection: Structural: no <body> tag", "", False),
    (200, "net::ERR_CONNECTION_REFUSED", "<body>x</body>", False),
    (None, "Blocked by anti-bot protection: timeout", "<body>x</body>", False),
])
def test_only_2xx_pages_with_html_survive_the_antibot_guess(status, message, html, kept):
    assert _small_page_flagged_as_blocked(crawl4ai_result(status, message, html)) is kept
