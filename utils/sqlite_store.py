"""Local page store in one SQLite file. Needs no account and no network."""
import os
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
create table if not exists pages (
    url text primary key,
    html text not null,
    title text,
    origin_id text not null,
    crawled_at text not null
);
create index if not exists pages_origin_id_idx on pages (origin_id);
"""


class SQLiteStorage:
    """Same methods as SupabaseClient, backed by a local SQLite file."""

    def __init__(self, path="data/crawler.db"):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.executescript(SCHEMA)

    def is_crawled(self, url):
        with self._lock:
            row = self._conn.execute("select 1 from pages where url = ?", (url,)).fetchone()
        return row is not None

    def save_page(self, url, html, title, run_id):
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                "insert into pages (url, html, title, origin_id, crawled_at) "
                "values (?, ?, ?, ?, ?) "
                "on conflict(url) do update set html = excluded.html, title = excluded.title, "
                "origin_id = excluded.origin_id, crawled_at = excluded.crawled_at",
                (url, html, title, run_id or "", now),
            )

    def get_page(self, url):
        with self._lock:
            row = self._conn.execute("select * from pages where url = ?", (url,)).fetchone()
        return dict(row) if row else None

    def list_pages(self, run_id):
        with self._lock:
            rows = self._conn.execute(
                "select * from pages where origin_id = ? order by crawled_at", (run_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def close(self):
        self._conn.close()
