# Measurements on the local demo site

Measured on 2026-12-09 with `devtools/measure.py`, on an Apple M3 Max, macOS
27.2.1, Python 3.12.13, Node 24.18.0, crawl4ai 0.9.6, Playwright 1.65.3
(Python) and 1.65.2 (`tscheck/`), Chromium headless shell 159, TypeScript
5.9.3. These runs replace an earlier set made with crawl4ai 0.5.0.post4 and
Playwright 1.50; the counts did not change.

**The model is a local fake.** `devtools/fake_services.py` answers the
OpenAI-compatible API with replies built by fixed Python rules. It is not a
language model. Its timings say nothing about real model latency or quality.
It is scripted to return two broken test cases per crawl (see "Scripted
faults" below) so that the QA gate has something to reject.

Raw data: `measurements-llm.json` (fake model) and `measurements-rules.json`
(no key, rules only).

## Setup

- Site: `devtools/demo_site`, served on `127.0.0.1` with a random port, so
  every URL has a `host:port`. Five pages; `/private/` is disallowed by
  `robots.txt`.
- Crawl settings: the defaults (max depth 2, max pages 20, 0.5 s delay
  between requests, robots.txt on, headless).
- Every stage ran, including `push` to a local bare git repository (not
  GitHub).
- After each run, the accepted tests were run with Playwright against the
  same demo site. That step is outside the pipeline and is listed on its own.
- The machine was shared with other work: the 1-minute load average was
  about 18 to 21 during the runs (16 cores). Treat timing differences of a
  second or so as noise.

## Results, fake model, 5 runs

Every run gave the same counts:

| What | Value |
|------|-------|
| Pages crawled | 4 of 5 (`/private/` skipped by robots.txt) |
| Tests generated | 17 |
| Accepted by the QA gate | 15 |
| Rejected by the QA gate | 2 (both scripted faults) |
| Tests inside code that compiled (first tsc pass) | 16 of 17 (94 %) |
| Accepted files that compile (second tsc pass) | 8 of 8 files (4 page objects, 4 specs), 5 of 5 runs |
| Model calls | 8 (2 per page) |
| Accepted tests that pass when run with Playwright | 15 of 15 in every run |

Stage timings in seconds:

| Stage | Median | Min | Max |
|-------|--------|-----|-----|
| crawl (browser start, robots.txt, 4 pages, 3 x 0.5 s delay) | 3.263 | 3.233 | 4.447 |
| analyze (fake model) | 0.018 | 0.017 | 0.073 |
| generate | 0.000 | 0.000 | 0.001 |
| compile (tsc, all files) | 0.808 | 0.704 | 0.826 |
| qa (static rules, fake model review) | 0.018 | 0.015 | 0.021 |
| recheck (tsc on accepted files) | 0.796 | 0.712 | 0.991 |
| write | 0.002 | 0.002 | 0.002 |
| push (local bare repository) | 0.352 | 0.345 | 0.389 |
| total | 5.356 | 5.122 | 6.457 |

Running the 15 accepted tests with Playwright (4 workers) took 1.86 to 4.05 s
(the first run includes browser start-up).

### Scripted faults

The fake model adds two broken cases per crawl:

| Test | Page | Rejected because |
|------|------|------------------|
| Checkout button completes the purchase | `/login/` | `unknown element 'checkoutButton': not on the page`, and tsc: `TS2339 Property 'checkoutButton' does not exist on type 'LoginPage'` |
| Subscribe button can be pressed | `/` | `no assertion: a test needs at least one expect step`; `last step is an action with nothing checked after it` |

So the 2 rejections show that the gate works. They are not a measure of how
often a real model writes bad tests.

## Results, no key (rules only), 5 runs

| What | Value |
|------|-------|
| Pages crawled | 4 |
| Tests generated | 23 |
| Accepted / rejected | 23 / 0 |
| Tests inside code that compiled | 23 of 23 |
| Accepted files that compile | 5 of 5 runs |
| Accepted tests that pass when run | 22 of 23 in every run |

The one failing test is "Every image has alt text" on `/`. The demo home page
has an image without an `alt` attribute, so the test finds a real defect.

Median total was 5.962 s (5.849 to 5.993): crawl 3.531, compile 0.978,
recheck 0.986, push 0.445, all other stages under 0.02. Running the 23 tests
took 7.6 to 8.1 s, most of it the failing alt-text test waiting for its
assertion timeout. The work per stage is the same in both modes except
analyze and qa.

## What a real model would need

Prompt sizes are real: they are exactly what a real model would be sent for
these pages. Token counts are estimated as characters / 4; no tokenizer and no
real model were used.

| Call | Per page | Prompt characters (median, min to max) | Estimated prompt tokens (mean) |
|------|----------|-----------------------------------------|-------------------------------|
| Generate test cases | 1 | 2,649 (1,769 to 2,793) | about 620 |
| Review tests | 1 | 4,164 (2,038 to 4,685) | about 940 |

That is about 1,560 prompt tokens per page, plus the model's replies, which
were not measured. The prompt carries the page model (element keys, labels,
link targets, form fields), not the raw HTML, so it stays small even for
large pages.
