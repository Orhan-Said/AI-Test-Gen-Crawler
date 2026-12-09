-- Table used by utils/SupabaseClient.py. Run once in the Supabase SQL editor.
-- One row per URL; a later crawl of the same URL updates the row.

create table if not exists public.pages (
  url        text primary key,
  html       text not null,
  title      text,
  origin_id  text not null,          -- run id of the crawl that last saved the page
  crawled_at timestamptz not null default now()
);

create index if not exists pages_origin_id_idx on public.pages (origin_id);

-- Row level security is on and no policy is added, so the anon key cannot
-- read or write this table. The crawler runs on a server: give it the
-- service role key in SUPABASE_KEY and never ship that key to a browser.
alter table public.pages enable row level security;

-- Upgrading a table made before this file existed (no primary key on url):
--   delete from public.pages a using public.pages b
--     where a.ctid < b.ctid and a.url = b.url;
--   alter table public.pages add primary key (url);
--   alter table public.pages add column if not exists crawled_at timestamptz not null default now();
