"""Run the whole pipeline: crawl, analyze, generate, compile, QA gate, recheck, write, push.

Command line:
    python main.py https://example.com/ --max-pages 10 --max-depth 2

Run `python main.py --help` for every option.
"""
import argparse
import asyncio
import logging
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

from analyzer import analyze_page
from compile_check import compile_files
from config import CrawlConfig, RunOptions
from crawler import crawl_website
from generator import page_file_path, render_page_object, render_spec_file, spec_file_path
from llm import LLMClient
from qa_validator import gate_page
from repo_integrator import integrate_with_repo
from report import write_report

logger = logging.getLogger(__name__)


class StageTimer:
    def __init__(self):
        self.seconds = {}

    @contextmanager
    def stage(self, name):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.seconds[name] = round(time.perf_counter() - start, 4)


def _unique_names(analyses):
    """Give pages that map to the same class name or slug a numeric suffix."""
    used = set()
    for analysis in analyses:
        model, n = analysis.model, 2
        base_class, base_slug = model.class_name, model.slug
        while model.slug in used or model.class_name in used:
            model.class_name = f"{base_class[:-4]}{n}Page"
            model.slug = f"{base_slug}-{n}"
            n += 1
        used.update((model.slug, model.class_name))


async def run_pipeline(start_url, crawl_config=None, options=None, *, storage=None, llm=None,
                       on_progress=None, run_id=None, fetcher=None):
    """Run every stage for one start URL and return the report dict.

    The report is also written to <output_dir>/<run_id>/qa_report.json and
    qa_report.md, next to the accepted test files.
    """
    crawl_config = crawl_config or CrawlConfig.from_env()
    options = options or RunOptions.from_env()
    run_id = run_id or str(uuid4())
    if options.analyzer_mode == "llm" and llm is None:
        raise ValueError("ANALYZER_MODE=llm needs OPENAI_API_KEY")
    timer = StageTimer()
    started = datetime.now(timezone.utc)
    total_start = time.perf_counter()

    def progress(stage, **info):
        if on_progress:
            on_progress(stage, info)

    progress("crawl")
    with timer.stage("crawl"):
        pages, skipped = await crawl_website(start_url, crawl_config, storage=storage,
                                             run_id=run_id, fetcher=fetcher)
    progress("analyze", pages_crawled=len(pages))

    analyzer_llm = None if options.analyzer_mode == "rules" else llm
    with timer.stage("analyze"):
        analyses = []
        for page in pages:
            analyses.append(await asyncio.to_thread(
                analyze_page, page.html, page.url, analyzer_llm, options.analyzer_mode))
        _unique_names(analyses)
        for analysis in analyses:
            for i, case in enumerate(analysis.test_cases, start=1):
                case["id"] = f"{analysis.model.slug}-{i}"
    progress("generate", pages_crawled=len(pages),
             tests_generated=sum(len(a.test_cases) for a in analyses))

    with timer.stage("generate"):
        rendered = []
        for analysis in analyses:
            model = analysis.model
            spec_source, ranges = render_spec_file(model, analysis.test_cases)
            rendered.append({"analysis": analysis, "page_source": render_page_object(model),
                             "spec_source": spec_source, "ranges": ranges})
    progress("compile")

    compile_result = None
    with timer.stage("compile"):
        if options.compile_check == "on" and rendered:
            files = {}
            for item in rendered:
                files[page_file_path(item["analysis"].model)] = item["page_source"]
                files[spec_file_path(item["analysis"].model)] = item["spec_source"]
            compile_result = await asyncio.to_thread(compile_files, files)
    progress("qa")

    with timer.stage("qa"):
        decisions = []
        for item in rendered:
            tests = _gate_inputs(item)
            verdicts = await asyncio.to_thread(gate_page, item["analysis"].model, tests,
                                               compile_result, llm)
            decisions.append((item, tests, verdicts))
    progress("recheck")

    with timer.stage("recheck"):
        accepted_files, test_rows = _accepted_files(decisions)
        final_compile = "skipped"
        if options.compile_check == "on" and accepted_files:
            final_errors = (await asyncio.to_thread(compile_files, accepted_files)).errors
            final_compile = "fail" if final_errors else "pass"
            if final_errors:
                raise RuntimeError("Accepted files do not compile: "
                                   + "; ".join(str(e) for e in final_errors[:3]))

    progress("write")
    out_dir = Path(options.output_dir) / run_id
    with timer.stage("write"):
        for rel, source in accepted_files.items():
            target = out_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")
    progress("push")

    pushed_branch = None
    with timer.stage("push"):
        if options.push and options.repo_url and accepted_files:
            pushed_branch = await asyncio.to_thread(integrate_with_repo, options.repo_url,
                                                    accepted_files)

    timer.seconds["total"] = round(time.perf_counter() - total_start, 4)
    accepted = sum(1 for row in test_rows if row["verdict"] == "accept")
    report = {
        "run_id": run_id,
        "start_url": start_url,
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "analyzer_mode": options.analyzer_mode,
        "model": ({"name": llm.config.model, "base_url": llm.config.base_url}
                  if llm is not None else None),
        "crawl": {
            "config": asdict(crawl_config),
            "pages": [{"url": p.url, "title": p.title, "depth": p.depth} for p in pages],
            "skipped": [{"url": url, "reason": reason} for url, reason in skipped],
        },
        "summary": {
            "pages_crawled": len(pages),
            "pages_with_accepted_tests": len({r["page"] for r in test_rows
                                              if r["verdict"] == "accept"}),
            "tests_generated": len(test_rows),
            "accepted": accepted,
            "rejected": len(test_rows) - accepted,
            "compile_pass": sum(1 for r in test_rows if r["checks"]["compile"] == "pass"),
            "compile_fail": sum(1 for r in test_rows if r["checks"]["compile"] == "fail"),
            "accepted_files_compile": final_compile,
        },
        "sources": [{"page": a["analysis"].model.url, "source": a["analysis"].source,
                     "note": a["analysis"].note} for a, _, _ in decisions],
        "timings": timer.seconds,
        "llm_usage": llm.usage.as_dict() if llm is not None else None,
        "tests": test_rows,
        "files": sorted(accepted_files),
        "output_dir": str(out_dir),
        "pushed_branch": pushed_branch,
    }
    write_report(out_dir, report)
    progress("done", **report["summary"])
    return report


def _gate_inputs(item):
    """One dict per test case with its rendered code and line range."""
    model = item["analysis"].model
    spec_lines = item["spec_source"].splitlines()
    tests = []
    for case in item["analysis"].test_cases:
        first, last = item["ranges"][case["id"]]
        tests.append({**case, "range": (first, last),
                      "code": "\n".join(spec_lines[first - 1:last]),
                      "spec_path": spec_file_path(model), "page_path": page_file_path(model)})
    return tests


def _accepted_files(decisions):
    files, rows = {}, []
    for item, tests, verdicts in decisions:
        analysis = item["analysis"]
        model = analysis.model
        by_id = {v["id"]: v for v in verdicts}
        keep = [t for t in tests if by_id[t["id"]]["verdict"] == "accept"]
        for test in tests:
            verdict = by_id[test["id"]]
            rows.append({"id": test["id"], "page": model.url, "title": test["title"],
                         "source": analysis.source, "verdict": verdict["verdict"],
                         "reasons": verdict["reasons"], "checks": verdict["checks"],
                         "steps": test["steps"], "code": test["code"]})
        if keep:
            spec_source, _ = render_spec_file(model, keep)
            files[page_file_path(model)] = item["page_source"]
            files[spec_file_path(model)] = spec_source
    return files, rows


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Crawl a site and generate gated Playwright tests.")
    parser.add_argument("url", help="start URL, for example https://example.com/")
    parser.add_argument("--max-depth", type=int, help="link depth from the start page (default 2)")
    parser.add_argument("--max-pages", type=int, help="pages to crawl at most (default 20)")
    parser.add_argument("--delay", type=float, dest="delay_seconds",
                        help="seconds between requests (default 0.5)")
    parser.add_argument("--include", action="append", dest="include_patterns",
                        help="regex a URL must match; repeat for more")
    parser.add_argument("--exclude", action="append", dest="exclude_patterns",
                        help="regex that drops a URL; repeat for more")
    parser.add_argument("--allow-other-hosts", action="store_const", const=False, dest="same_host",
                        help="follow links to other hosts too")
    parser.add_argument("--ignore-robots", action="store_const", const=False,
                        dest="respect_robots", help="do not read robots.txt")
    parser.add_argument("--headed", action="store_const", const=False, dest="headless",
                        help="show the browser window")
    parser.add_argument("--reuse-stored", action="store_const", const=True,
                        dest="reuse_stored_pages", help="use stored HTML instead of refetching")
    parser.add_argument("--analyzer", choices=("auto", "llm", "rules"), dest="analyzer_mode")
    parser.add_argument("--skip-compile", action="store_const", const="skip",
                        dest="compile_check", help="do not run tsc (static rules still gate)")
    parser.add_argument("--push", action="store_const", const=True,
                        help="push accepted tests to REPO_URL on a new branch")
    parser.add_argument("--repo-url", help="target repository (overrides REPO_URL)")
    parser.add_argument("--output-dir", help="where run folders go (default outputs)")
    parser.add_argument("--storage", choices=("sqlite", "supabase", "none"),
                        help="page store (default sqlite, or STORAGE)")
    return parser


def main(argv=None):
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = build_arg_parser().parse_args(argv)
    from utils.storage import get_storage  # pylint: disable=import-outside-toplevel

    crawl_config = CrawlConfig.from_env(
        max_depth=args.max_depth, max_pages=args.max_pages, delay_seconds=args.delay_seconds,
        include_patterns=args.include_patterns, exclude_patterns=args.exclude_patterns,
        same_host=args.same_host, respect_robots=args.respect_robots, headless=args.headless,
        reuse_stored_pages=args.reuse_stored_pages)
    options = RunOptions.from_env(analyzer_mode=args.analyzer_mode,
                                  compile_check=args.compile_check, push=args.push,
                                  repo_url=args.repo_url, output_dir=args.output_dir)
    storage = get_storage(args.storage)
    try:
        report = asyncio.run(run_pipeline(args.url, crawl_config, options, storage=storage,
                                          llm=LLMClient.from_env()))
    finally:
        if storage is not None:
            storage.close()
    summary = report["summary"]
    print(f"Run {report['run_id']}: {summary['pages_crawled']} pages, "
          f"{summary['tests_generated']} tests, {summary['accepted']} accepted, "
          f"{summary['rejected']} rejected. Report: {report['output_dir']}/qa_report.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
