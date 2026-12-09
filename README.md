# AI Test Gen Crawler

Give it a start URL. It crawls the site within limits you set, writes a
Playwright page object and a set of Playwright tests in TypeScript for each
page, and puts every test through a QA gate. Only tests that pass the gate
are written out (and, if you ask, pushed to a new branch of a git
repository). A report lists every test as accepted or rejected, with reasons.

It runs with no accounts and no API keys. A key for an OpenAI-compatible
model adds model-written test cases and a model review step.

## What happens in a run

| Stage | What it does | File |
|-------|--------------|------|
| crawl | Headless Chromium (through crawl4ai) visits pages breadth first, within max depth, max pages, a delay between requests, include and exclude patterns, the same-host rule and robots.txt. Each page is saved to the page store. | `crawler.py` |
| analyze | Reads each page into a page model: navigation, headings, links, buttons, form fields and images, each with a key and a Playwright locator. Then writes test cases for it (see below). | `analyzer.py` |
| generate | Turns the page model into `pages/<page>.page.ts` and the cases into `tests/<page>.spec.ts`. | `generator.py` |
| compile | Runs `tsc --noEmit` over every generated file and maps each error to the test it falls in. | `compile_check.py` |
| qa | Accepts or rejects each test (see "The QA gate"). | `qa_validator.py` |
| recheck | Rebuilds each spec file from its accepted tests only and runs `tsc` again on those files. The run fails if they do not compile. | `main.py` |
| write | Writes the accepted files and `qa_report.json` and `qa_report.md` to `outputs/<run id>/`. | `main.py`, `report.py` |
| push | Optional. Clones `REPO_URL`, commits the accepted files on a new branch `auto-generated-tests-<time>` and pushes it. It does not open a pull request. | `repo_integrator.py` |

## Where the model is used, and where it is not

Test cases come from one of two places, per page:

- **Rules** (`ANALYZER_MODE=rules`, or `auto` with no key). Fixed rules over
  the page model: the page title, the main heading, the navigation, each
  same-site link (click it, check the URL), images without alt text, buttons
  outside forms, and for each form "fields accept input" and "does not submit
  with empty required fields". No network calls.
- **Model** (`ANALYZER_MODE=llm`, or `auto` with a key). The model is sent the
  page model as JSON (not the raw HTML) and asked for up to 8 test cases in a
  fixed step format. The reply is checked against a JSON schema
  (`schemas.py`). If the call fails or the reply does not match, the rules
  are used for that page and the report says so.

Both sources use the same step format, so the generator can turn any valid
case into TypeScript that uses the page object's locators.

## The QA gate

A test is accepted only when every check that ran says yes:

1. **Schema**: the case matches the test case schema.
2. **Static rules**: it opens the page first; it has at least one assertion;
   it does not end on an action; every element it uses is on the page; fills
   and selects target form fields with non-empty values, and selects use a
   real option; it does not click a link to another host; URL checks use a
   path; its title and steps do not duplicate another test on the page.
3. **Compile**: `tsc` reports no error inside the test, and none in the page
   object or the file header.
4. **Model review** (only with a key): the model returns
   `{"verdicts": [{"id", "verdict": "accept" | "reject", "reasons": [...]}]}`,
   checked against a schema. Tests that failed checks 1 to 3 are not sent. If
   the call fails, the reply does not match the schema, or a test gets no
   verdict, those tests are rejected (the gate fails closed).

Without a key, checks 1 to 3 still gate. With `COMPILE_CHECK=skip`, check 3
is skipped and the report marks it as skipped.

## Quick start with no keys

Needs Python 3.12 or later (some locked packages, such as numpy and scipy
pulled in by crawl4ai, need 3.12) and Node 20.9 or later (24 tested).

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium
(cd tscheck && npm ci)        # tsc and Playwright types for the compile check

# Terminal 1: the demo site
python3 -m http.server 8765 --directory devtools/demo_site

# Terminal 2: a run with rules only
.venv/bin/python main.py http://127.0.0.1:8765/
```

The last line prints the report path, for example
`outputs/<run id>/qa_report.md`.

To try the model path without a real model, start the local fake (it is not
a model; it builds replies with fixed rules, and adds two broken cases on
purpose so the gate has something to reject):

```bash
.venv/bin/python devtools/fake_services.py --port 8766
OPENAI_API_KEY=fake OPENAI_BASE_URL=http://127.0.0.1:8766/v1 \
  .venv/bin/python main.py http://127.0.0.1:8765/
```

## Setup with keys

Copy `.env.example` to `.env` and fill in what you need. Every value is
optional.

- **Model**: `OPENAI_API_KEY`, and optionally `OPENAI_MODEL` (default
  `gpt-4o-mini`) and `OPENAI_BASE_URL` for any OpenAI-compatible server. The
  model must support `response_format: {"type": "json_object"}`.
- **Supabase**: run `sql/supabase_schema.sql` in the Supabase SQL editor, then
  set `STORAGE=supabase`, `SUPABASE_URL` and `SUPABASE_KEY`. The SQL turns on
  row level security with no policies, so use the service role key, on the
  server only.
- **Push**: `PUSH_TO_REPO=true` (or `--push`) and `REPO_URL`. For an `https`
  URL also set `GITHUB_TOKEN`; it is passed to git as an HTTP header through
  the environment, not in the URL. A local path needs no token.

## Running

### Command line

```bash
.venv/bin/python main.py https://example.com/ --max-pages 10 --max-depth 1 \
  --exclude '/logout' --exclude '\.pdf$'
```

| Option | Variable | Default | Meaning |
|--------|----------|---------|---------|
| `--max-depth N` | `CRAWL_MAX_DEPTH` | 2 | Links followed from the start page. 0 crawls only the start page. |
| `--max-pages N` | `CRAWL_MAX_PAGES` | 20 | Pages crawled at most. |
| `--delay S` | `CRAWL_DELAY_SECONDS` | 0.5 | Seconds between requests. A larger robots.txt `Crawl-delay` wins. |
| `--include RE` | `CRAWL_INCLUDE` (comma-separated) | none | Python regex; a URL must match one. The start URL is always crawled. |
| `--exclude RE` | `CRAWL_EXCLUDE` (comma-separated) | none | Python regex; a matching URL is skipped. |
| `--allow-other-hosts` | `CRAWL_SAME_HOST=false` | same host only | "Same host" means same scheme, host and port. |
| `--ignore-robots` | `CRAWL_RESPECT_ROBOTS=false` | robots.txt on | A 4xx robots.txt means no rules; a 5xx or no answer means crawl nothing (RFC 9309). |
| `--headed` | `CRAWL_HEADLESS=false` | headless | Show the browser window. |
| `--reuse-stored` | `CRAWL_REUSE_STORED_PAGES=true` | off | Use HTML already in the page store instead of fetching again. |
| `--analyzer MODE` | `ANALYZER_MODE` | auto | `auto`, `llm` or `rules`. |
| `--skip-compile` | `COMPILE_CHECK=skip` | on | Skip tsc. |
| `--push` | `PUSH_TO_REPO=true` | off | Push accepted files to `REPO_URL`. |
| `--repo-url URL` | `REPO_URL` | none | Target repository. |
| `--output-dir DIR` | `OUTPUT_DIR` | `outputs` | Where run folders go. |
| `--storage KIND` | `STORAGE` | sqlite | `sqlite` (file at `SQLITE_PATH`, default `data/crawler.db`), `supabase` or `none`. |

The crawler reads links from the rendered HTML itself rather than from
crawl4ai's internal and external lists (crawl4ai 0.5 put every link on a
`host:port` site in the external list), so local sites such as
`http://127.0.0.1:8765/` crawl fully.

crawl4ai 0.9 marks a short page (under 50 KB with little visible text) as
"blocked by anti-bot protection" and fails it. The crawler does not try to
get past bot protection, so when such a page answered with a 2xx status and
has HTML, it is kept and a warning is logged. Pages that answer 403, 429 or
503 still fail and are listed as skipped.

### API

```bash
.venv/bin/uvicorn api:app --port 8000
```

| Method | Path | Body or answer |
|--------|------|----------------|
| `POST` | `/crawl` | Body: `{"url": "...", "max_depth", "max_pages", "delay_seconds", "include_patterns", "exclude_patterns", "same_host", "respect_robots", "analyzer_mode", "push"}`; only `url` is required. Answers 202 with `run_id`, `status_url` and `results_url`. |
| `GET` | `/status/{run_id}` | `state` (`queued`, `running`, `done`, `failed`), current `stage`, counts so far, `error`, timings. |
| `GET` | `/results/{run_id}` | The full report: every test with verdict, reasons and code. 409 until the run is done. |
| `GET` | `/runs` | Status of every run since the server started. |

Run state lives in memory and is lost on restart; report files stay on disk.
`CORS_ORIGINS` (comma-separated, default `http://localhost:3000`) sets which
browser origins may call the API. The API makes the server's browser open any
URL it is given, so run it on your own machine or network, not on the public
internet.

### Web UI

```bash
cd UI
npm ci
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

Open `http://localhost:3000`, enter a URL, max pages and max depth. The page
shows each stage as it runs, then the counts and a table of every test with
its verdict and reasons. `NEXT_PUBLIC_API_URL` is read at build time.

## Output

`outputs/<run id>/` holds:

- `pages/<page>.page.ts` and `tests/<page>.spec.ts` for pages with at least
  one accepted test. The specs use absolute URLs, so they run without a
  `baseURL`.
- `qa_report.json`: crawl settings, crawled and skipped URLs with reasons,
  counts, stage timings, model usage, and every test with its steps, code,
  checks, verdict and reasons.
- `qa_report.md`: the same, as tables.

## Tests and lint

```bash
.venv/bin/python -m pytest              # 81 tests
.venv/bin/python -m pytest -m "not e2e" # skip the 2 browser tests
.venv/bin/python -m flake8 --config .flake8 *.py utils/*.py tests/*.py devtools/*.py
.venv/bin/python -m pylint --rcfile=.pylintrc *.py utils/*.py tests/*.py devtools/*.py
```

The suite covers the crawl limits, the analyzer in both modes, generated code
compiling with tsc, the QA gate's accept and reject paths, both page stores,
the push to a local bare repository, the API, and two end-to-end runs against
the demo site with a real headless browser (one with the fake model, one with
no key). The end-to-end tests skip themselves if Chromium or `tscheck/` is
not installed.

## Dependencies

`requirements.in` and `requirements-dev.in` list only what the code and the
tools import, with lower bounds. `requirements.txt` and
`requirements-dev.txt` are full pinned locks compiled from them with
pip-tools on Python 3.12:

```bash
pip install pip-tools
pip-compile --strip-extras --output-file requirements.txt requirements.in
pip-compile --strip-extras --output-file requirements-dev.txt requirements-dev.in
pip-audit -r requirements.txt && pip-audit -r requirements-dev.txt
```

crawl4ai brings in most of the tree, including a litellm fork
(`unclecode-litellm`), nltk, numpy, scipy, shapely and pillow, although this
project does not use those features.

`tscheck/` pins `@playwright/test` to the same release as the Python
`playwright` package (1.65), so both use the same Chromium download.

## Measurements

From `devtools/measure.py`, 5 runs on the demo site with the local fake model
(not a real model). Full method and numbers: `docs/measurements.md`.

| What | Result |
|------|--------|
| Pages crawled | 4 (the fifth is disallowed by robots.txt) |
| Tests generated, accepted, rejected | 17, 15, 2 (the 2 are faults the fake adds on purpose) |
| Accepted files that compile | 100 % (5 of 5 runs) |
| Accepted tests that pass when run with Playwright | 15 of 15 |
| Median total time | 5.4 s, of which crawl 3.3 s (including 3 x 0.5 s delay) and two tsc passes 1.6 s |
| Prompt size a real model would get | about 1,560 tokens per page (estimate: characters / 4), 2 calls per page |

## Limits

- Real model quality and latency have not been measured; only the local fake
  has been run.
- Tests check what the page showed at crawl time. They do not log in, and
  forms are only filled, not submitted with valid data.
- Crawling is one page at a time. There is no sitemap support and no login.
- Run state in the API is in memory. Nothing is realtime; the UI polls once
  a second.
- Pushing creates a branch; it does not open a pull request or run CI.

## Licence

GPL-3.0. See `LICENSE`.
