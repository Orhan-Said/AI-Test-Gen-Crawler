"""Page store in a Supabase (PostgREST) table named pages.

Create the table with sql/supabase_schema.sql first.
"""
import os
from datetime import datetime, timezone

from supabase import create_client


class SupabaseClient:
    """Stores one row per URL. Saving a URL again updates its row."""

    def __init__(self, url=None, key=None):
        supabase_url = url or os.getenv("SUPABASE_URL")
        supabase_key = key or os.getenv("SUPABASE_KEY")
        if not supabase_url or not supabase_key:
            raise ValueError("Supabase needs SUPABASE_URL and SUPABASE_KEY.")
        self.supabase = create_client(supabase_url, supabase_key)

    def _pages(self):
        return self.supabase.table("pages")

    def is_crawled(self, url):
        """True when the URL already has a row. Errors are raised, not hidden."""
        result = self._pages().select("url").eq("url", url).limit(1).execute()
        return len(result.data) > 0

    def save_page(self, url, html, title, run_id):
        self._pages().upsert({
            "url": url,
            "html": html,
            "title": title,
            "origin_id": run_id,
            "crawled_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="url").execute()

    def get_page(self, url):
        result = self._pages().select("*").eq("url", url).limit(1).execute()
        return result.data[0] if result.data else None

    def list_pages(self, run_id):
        result = self._pages().select("*").eq("origin_id", run_id).order("crawled_at").execute()
        return list(result.data)

    def close(self):
        """Nothing to close; present so both stores share one interface."""
