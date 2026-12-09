"""Time the pipeline on the local demo site, N runs, and summarise.

The model is the local fake in fake_services.py, NOT a real model. Its
timings say nothing about real model latency. Prompt sizes are real: they
are what a real model would be sent for the same pages.

Usage:
  python devtools/measure.py --runs 5 --out docs/measurements.json [--run-tests] [--mode llm]

--run-tests also runs the accepted tests with Playwright (from tscheck/)
against the demo site and counts how many pass. That step is outside the
pipeline and is reported on its own.
"""
import argparse
import asyncio
import functools
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "devtools"))

# pylint: disable=wrong-import-position
import fake_services  # noqa: E402
from config import CrawlConfig, LLMConfig, RunOptions  # noqa: E402
from llm import LLMClient  # noqa: E402
from main import run_pipeline  # noqa: E402
from utils.sqlite_store import SQLiteStorage  # noqa: E402

STAGES = ("crawl", "analyze", "generate", "compile", "qa", "recheck", "write", "push", "total")
PLAYWRIGHT_CONFIG = """import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir: './tests', reporter: [['json', { outputFile: 'results.json' }]],
  use: { headless: true }, workers: 4 });
"""


FAKE_NOTE = ("Model is a LOCAL FAKE (devtools/fake_services.py), not a real model. "
             "Model timings are not real model latency. Token figures are estimates: "
             "prompt characters / 4.")
RULES_NOTE = "No model: ANALYZER_MODE=rules, no key. Test cases come from fixed rules."


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve_demo_site():
    handler = functools.partial(QuietHandler, directory=str(ROOT / "devtools" / "demo_site"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


def run_accepted_tests(output_dir):
    """Run the accepted tests with Playwright. Returns (passed, failed, seconds)."""
    playwright = ROOT / "tscheck" / "node_modules" / ".bin" / "playwright"
    workdir = Path(tempfile.mkdtemp(dir=ROOT / "tscheck" / ".work"))
    for sub in ("pages", "tests"):
        if (Path(output_dir) / sub).exists():
            subprocess.run(["cp", "-R", str(Path(output_dir) / sub), str(workdir)], check=True)
    (workdir / "playwright.config.ts").write_text(PLAYWRIGHT_CONFIG, encoding="utf-8")
    subprocess.run([str(playwright), "test"], cwd=workdir, capture_output=True, check=False,
                   timeout=600)
    stats = json.loads((workdir / "results.json").read_text(encoding="utf-8"))["stats"]
    subprocess.run(["rm", "-rf", str(workdir)], check=True)
    return stats["expected"], stats["unexpected"], round(stats["duration"] / 1000, 3)


def seeded_bare_repo(scratch):
    """A local bare repository with one commit, standing in for GitHub."""
    seed, bare = scratch / "seed", scratch / "target.git"
    commands = [["git", "init", "-q", "-b", "main", str(seed)],
                ["git", "-C", str(seed), "-c", "user.name=measure", "-c", "user.email=m@x.test",
                 "commit", "-q", "--allow-empty", "-m", "init"],
                ["git", "clone", "-q", "--bare", str(seed), str(bare)]]
    for command in commands:
        subprocess.run(command, check=True)
    return str(bare)


def summarize(values):
    return {"median": round(statistics.median(values), 4), "min": round(min(values), 4),
            "max": round(max(values), 4)}


def prompt_sizes(log_path):
    """Prompt characters per task from the fake server's request log."""
    sizes = {}
    for line in Path(log_path).read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry.get("svc") == "openai":
            sizes.setdefault(entry["task"], []).append(entry["prompt_chars"])
    return sizes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--mode", choices=("llm", "rules"), default="llm")
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()

    scratch = Path(tempfile.mkdtemp(prefix="measure-"))
    os.environ.setdefault("CRAWL4_AI_BASE_DIRECTORY", str(scratch))
    site, site_url = serve_demo_site()
    repo_url = seeded_bare_repo(scratch)
    fake, fake_url = fake_services.start_server(log_path=str(scratch / "fake.jsonl"))
    runs = []
    try:
        for index in range(args.runs):
            llm = (LLMClient(LLMConfig(api_key="fake", base_url=f"{fake_url}/v1",
                                       model="local-fake"))
                   if args.mode == "llm" else None)
            storage = SQLiteStorage(str(scratch / f"run{index}.db"))
            report = asyncio.run(run_pipeline(
                site_url, CrawlConfig(), RunOptions(output_dir=str(scratch / "out"),
                                                    analyzer_mode="auto", push=True,
                                                    repo_url=repo_url),
                storage=storage, llm=llm))
            row = {"run": index + 1, "timings": report["timings"], **report["summary"],
                   "llm_calls": report["llm_usage"]["calls"] if report["llm_usage"] else 0}
            if args.run_tests:
                passed, failed, seconds = run_accepted_tests(report["output_dir"])
                row.update(run_passed=passed, run_failed=failed, run_seconds=seconds)
            runs.append(row)
            print(json.dumps(row))
    finally:
        site.shutdown()
        fake.shutdown()

    sizes = prompt_sizes(scratch / "fake.jsonl") if args.mode == "llm" else {}
    pages = runs[0]["pages_crawled"]
    result = {
        "note": (FAKE_NOTE if args.mode == "llm" else RULES_NOTE),
        "mode": args.mode,
        "crawl_config": "defaults: max depth 2, max pages 20, delay 0.5 s, robots.txt on",
        "push_target": "local bare git repository, not GitHub",
        "runs": runs,
        "stages": {s: summarize([r["timings"][s] for r in runs]) for s in STAGES},
        "prompt_chars_per_request": {task: summarize(v) for task, v in sizes.items()},
        "estimated_prompt_tokens_per_page": {
            task: round(sum(v) / len(v) / 4) for task, v in sizes.items()},
        "pages_per_run": pages,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("stages", "estimated_prompt_tokens_per_page")},
                     indent=1))


if __name__ == "__main__":
    main()
