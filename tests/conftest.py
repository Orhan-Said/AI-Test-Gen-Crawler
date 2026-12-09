import functools
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "devtools"))

import fake_services  # noqa: E402  pylint: disable=wrong-import-position
from crawler import FetchResult  # noqa: E402  pylint: disable=wrong-import-position

DEMO_SITE = ROOT / "devtools" / "demo_site"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def demo_site_url():
    """The demo site on 127.0.0.1 with a random port, so URLs have host:port."""
    handler = functools.partial(QuietHandler, directory=str(DEMO_SITE))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


@pytest.fixture()
def fake_services_url(tmp_path):
    server, url = fake_services.start_server(log_path=str(tmp_path / "fake.jsonl"))
    yield url
    server.shutdown()


class DictFetcher:
    """Serves HTML from a dict and records the order of fetches."""

    def __init__(self, pages):
        self.pages = pages
        self.fetched = []

    async def fetch(self, url):
        self.fetched.append(url)
        if url not in self.pages:
            raise RuntimeError("404")
        html = self.pages[url]
        title = html.split("<title>")[1].split("</title>")[0] if "<title>" in html else ""
        return FetchResult(html=html, title=title, status=200)


class AllowAll:
    def can_fetch(self, _url):
        return True

    def crawl_delay(self, _url):
        return 0


def page(title, *links):
    anchors = "".join(f'<a href="{href}">{href}</a>' for href in links)
    return f"<html><head><title>{title}</title></head><body><h1>{title}</h1>{anchors}</body></html>"


@pytest.fixture()
def site_graph():
    """A small linked site: depth 0 -> 1 -> 2 -> 3, plus an external link."""
    base = "http://site.test:8080"
    return {
        f"{base}/": page("Home", "/a/", "/b/", "https://other.test/x", "/a/#top"),
        f"{base}/a/": page("A", "/a/deep/", "/"),
        f"{base}/b/": page("B", "/admin/", "/b/?q=1"),
        f"{base}/b/?q=1": page("B query"),
        f"{base}/a/deep/": page("Deep", "/a/deep/deeper/"),
        f"{base}/a/deep/deeper/": page("Deeper"),
        f"{base}/admin/": page("Admin"),
    }
