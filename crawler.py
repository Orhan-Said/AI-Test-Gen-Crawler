"""Breadth-first crawler with real limits.

The crawl loop is plain Python. Fetching a page is delegated to a fetcher
object, by default Crawl4AIFetcher (a headless Chromium through crawl4ai).
Links are read from the rendered HTML here, not from crawl4ai's
internal/external split: crawl4ai 0.5 marked every link on a host:port site
(for example http://127.0.0.1:8765/) as external, and keeping link rules in
one place makes them testable without a browser.
"""
import asyncio
import logging
import os
import re
import urllib.error
import urllib.request
import urllib.robotparser
from collections import deque
from dataclasses import dataclass
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from config import CrawlConfig

logger = logging.getLogger(__name__)

DEFAULT_PORTS = {"http": 80, "https": 443}
ANTIBOT_PREFIX = "Blocked by anti-bot protection"


@dataclass(frozen=True)
class CrawledPage:
    url: str
    title: str
    html: str
    depth: int


@dataclass(frozen=True)
class FetchResult:
    html: str
    title: str
    status: int | None = None
    final_url: str | None = None  # after redirects


def normalize_url(url):
    """Lower-case scheme and host, drop the default port and the fragment.

    Returns None for anything that is not http or https.
    """
    url, _ = urldefrag(url.strip())
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    port = parts.port
    netloc = host if port in (None, DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def host_key(url):
    """scheme://host[:port] of a normalized URL, used for the same-host rule."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def extract_links(html, page_url):
    """Return normalized absolute http(s) links found in <a href> tags, in page order."""
    soup = BeautifulSoup(html, "html.parser")
    base_tag = soup.find("base", href=True)
    base = urljoin(page_url, base_tag["href"]) if base_tag else page_url
    seen = set()
    links = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        absolute = normalize_url(urljoin(base, href))
        if absolute and absolute not in seen:
            seen.add(absolute)
            links.append(absolute)
    return links


def url_allowed(url, start_url, config):
    """Apply the same-host rule and the include and exclude patterns."""
    if config.same_host and host_key(url) != host_key(start_url):
        return False
    if config.include_patterns and not any(re.search(p, url) for p in config.include_patterns):
        return False
    return not any(re.search(p, url) for p in config.exclude_patterns)


class RobotsPolicy:
    """Reads robots.txt once per host and answers can_fetch and crawl_delay.

    Follows RFC 9309: a 4xx answer means no rules, a 5xx answer or a network
    error means nothing may be fetched.
    """

    def __init__(self, user_agent, opener=None):
        self.user_agent = user_agent
        self._opener = opener or self._fetch
        self._parsers = {}

    def _fetch(self, robots_url):
        request = urllib.request.Request(robots_url, headers={"User-Agent": self.user_agent})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            return error.code, ""
        except (urllib.error.URLError, OSError) as error:
            logger.warning("robots.txt unreachable at %s: %s", robots_url, error)
            return None, ""

    def _parser(self, url):
        key = host_key(url)
        if key not in self._parsers:
            status, body = self._opener(f"{key}/robots.txt")
            parser = urllib.robotparser.RobotFileParser()
            if status is not None and 200 <= status < 300:
                parser.parse(body.splitlines())
            elif status is not None and 400 <= status < 500:
                parser.allow_all = True
            else:
                parser.disallow_all = True
            self._parsers[key] = parser
        return self._parsers[key]

    def can_fetch(self, url):
        return self._parser(url).can_fetch(self.user_agent, url)

    def crawl_delay(self, url):
        return self._parser(url).crawl_delay(self.user_agent) or 0


def _small_page_flagged_as_blocked(result):
    """True when crawl4ai failed a page only because its anti-bot guess fired.

    crawl4ai 0.9 marks a 2xx page under 50 KB with little visible text as
    "blocked" (for example a short team page). This crawler does not try to
    get past bot protection, so a 2xx answer with HTML is kept as the page;
    a real block page usually answers 403, 429 or 503 and still fails.
    """
    status = result.status_code or 0
    message = result.error_message or ""
    if message.startswith(ANTIBOT_PREFIX) and 200 <= status < 300 and result.html:
        logger.warning("Keeping %s although crawl4ai flagged it: %s", result.url, message)
        return True
    return False


class Crawl4AIFetcher:
    """Fetches rendered HTML with crawl4ai. Use as an async context manager."""

    def __init__(self, config):
        # crawl4ai 0.9 prints an advert for its hosted service unless this is set.
        os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")
        # Imported here so tests that inject a fake fetcher do not load a browser stack.
        # pylint: disable-next=import-outside-toplevel
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig

        self._browser_config = BrowserConfig(
            browser_type="chromium",
            headless=config.headless,
            user_agent=config.user_agent,
            verbose=False,
        )
        self._run_config = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            check_robots_txt=False,  # handled by RobotsPolicy, which also works for host:port
            page_timeout=config.page_timeout_ms,
            verbose=False,
        )
        self._crawler_cls = AsyncWebCrawler
        self._crawler = None

    async def __aenter__(self):
        self._crawler = self._crawler_cls(config=self._browser_config)
        await self._crawler.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self._crawler.__aexit__(*exc)

    async def fetch(self, url):
        result = await self._crawler.arun(url=url, config=self._run_config)
        if not result.success and not _small_page_flagged_as_blocked(result):
            raise RuntimeError(result.error_message or "crawl4ai reported failure")
        title = (result.metadata or {}).get("title") or ""
        return FetchResult(html=result.html, title=title, status=result.status_code,
                           final_url=result.redirected_url)


async def crawl_website(start_url, config=None, *, storage=None, run_id=None, fetcher=None,
                        robots=None, sleep=asyncio.sleep):
    """Crawl breadth first from start_url within the limits in config.

    Args:
        start_url: first page to fetch.
        config: CrawlConfig. Defaults to CrawlConfig.from_env().
        storage: optional storage with get_page and save_page. Each fetched
            page is saved. With config.reuse_stored_pages, a stored page is
            used instead of fetching it again.
        run_id: id saved with each page.
        fetcher: object with an async fetch(url) -> FetchResult. Defaults
            to a Crawl4AIFetcher.
        robots: object with can_fetch(url) and crawl_delay(url). Defaults
            to RobotsPolicy when config.respect_robots is on.
        sleep: async sleep function, replaceable in tests.

    Returns:
        (pages, skipped): a list of CrawledPage in crawl order, and a list of
        (url, reason) pairs for URLs that were seen but not crawled.
    """
    config = config or CrawlConfig.from_env()
    start = normalize_url(start_url)
    if not start:
        raise ValueError(f"Not an http or https URL: {start_url!r}")
    if robots is None and config.respect_robots:
        robots = RobotsPolicy(config.user_agent)

    if fetcher is None:
        async with Crawl4AIFetcher(config) as browser_fetcher:
            return await _crawl(start, config, storage=storage, run_id=run_id,
                                fetcher=browser_fetcher, robots=robots, sleep=sleep)
    return await _crawl(start, config, storage=storage, run_id=run_id, fetcher=fetcher,
                        robots=robots, sleep=sleep)


async def _crawl(start, config, *, storage, run_id, fetcher, robots, sleep):
    queue = deque([(start, 0)])
    queued = {start}
    pages = []
    skipped = []
    fetched_any = False

    while queue and len(pages) < config.max_pages:
        url, depth = queue.popleft()

        if robots is not None and not await asyncio.to_thread(robots.can_fetch, url):
            skipped.append((url, "disallowed by robots.txt"))
            logger.info("Skip %s: disallowed by robots.txt", url)
            continue

        page = _stored_page(storage, url, depth) if config.reuse_stored_pages else None
        base_url = url
        if page is None:
            if fetched_any:
                delay = config.delay_seconds
                if robots is not None:
                    delay = max(delay, await asyncio.to_thread(robots.crawl_delay, url))
                await sleep(delay)
            fetched_any = True
            try:
                logger.info("Fetch %s (depth %d)", url, depth)
                result = await fetcher.fetch(url)
            except Exception as error:
                skipped.append((url, f"fetch failed: {error}"))
                logger.warning("Fetch failed for %s: %s", url, error)
                continue
            base_url = normalize_url(result.final_url or url) or url
            if config.same_host and host_key(base_url) != host_key(start):
                skipped.append((url, f"redirected to another host: {base_url}"))
                continue
            page = CrawledPage(url=url, title=result.title, html=result.html, depth=depth)
            if storage is not None:
                storage.save_page(url=url, html=page.html, title=page.title, run_id=run_id)
        pages.append(page)

        for link in extract_links(page.html, base_url):
            if link in queued:
                continue
            queued.add(link)
            if depth + 1 > config.max_depth:
                skipped.append((link, f"deeper than max depth {config.max_depth}"))
            elif not url_allowed(link, start, config):
                skipped.append((link, "outside host or URL patterns"))
            else:
                queue.append((link, depth + 1))

    skipped.extend((url, f"page limit {config.max_pages} reached") for url, _ in queue)
    return pages, skipped


def _stored_page(storage, url, depth):
    if storage is None or not storage.is_crawled(url):
        return None
    row = storage.get_page(url)
    if not row or not row.get("html"):
        return None
    logger.info("Reuse stored page %s", url)
    return CrawledPage(url=url, title=row.get("title") or "", html=row["html"], depth=depth)
