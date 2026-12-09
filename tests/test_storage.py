# pylint: disable=redefined-outer-name,unused-argument,use-implicit-booleaness-not-comparison
import pytest

from utils.sqlite_store import SQLiteStorage
from utils.storage import get_storage
from utils.SupabaseClient import SupabaseClient

FAKE_KEY = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.ZmFrZQ"


@pytest.fixture(params=["sqlite", "supabase"])
def store(request, tmp_path):
    if request.param == "sqlite":
        yield SQLiteStorage(str(tmp_path / "pages.db"))
    else:
        url = request.getfixturevalue("fake_services_url")
        yield SupabaseClient(url=url, key=FAKE_KEY)


def test_is_crawled_is_false_then_true(store):
    # The old SupabaseClient.isCrawled called len() on the response object,
    # raised, and returned None, so every URL looked new.
    assert store.is_crawled("http://x.test/") is False
    store.save_page("http://x.test/", "<html></html>", "X", "run-1")
    assert store.is_crawled("http://x.test/") is True


def test_saving_a_url_again_updates_one_row(store):
    store.save_page("http://x.test/", "<p>old</p>", "Old", "run-1")
    store.save_page("http://x.test/", "<p>new</p>", "New", "run-2")
    row = store.get_page("http://x.test/")
    assert (row["html"], row["title"], row["origin_id"]) == ("<p>new</p>", "New", "run-2")
    assert store.list_pages("run-1") == []
    assert [r["url"] for r in store.list_pages("run-2")] == ["http://x.test/"]


def test_get_page_returns_none_for_unknown_urls(store):
    assert store.get_page("http://nothing.test/") is None


def test_sqlite_file_persists_between_connections(tmp_path):
    path = str(tmp_path / "sub" / "pages.db")
    first = SQLiteStorage(path)
    first.save_page("http://x.test/", "<p/>", "X", "r")
    first.close()
    assert SQLiteStorage(path).is_crawled("http://x.test/")


def test_storage_factory(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "a.db"))
    assert isinstance(get_storage("sqlite"), SQLiteStorage)
    assert get_storage("none") is None
    with pytest.raises(ValueError):
        get_storage("mongo")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        get_storage("supabase")
