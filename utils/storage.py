"""Pick a page store from the STORAGE variable: sqlite (default), supabase or none."""
import os

from utils.sqlite_store import SQLiteStorage


def get_storage(kind=None):
    kind = (kind or os.getenv("STORAGE") or "sqlite").strip().lower()
    if kind == "sqlite":
        return SQLiteStorage(os.getenv("SQLITE_PATH") or "data/crawler.db")
    if kind == "supabase":
        from utils.SupabaseClient import SupabaseClient  # pylint: disable=import-outside-toplevel
        return SupabaseClient()
    if kind == "none":
        return None
    raise ValueError(f"STORAGE must be sqlite, supabase or none, not {kind!r}")
