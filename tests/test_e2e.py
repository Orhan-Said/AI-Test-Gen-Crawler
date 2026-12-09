"""End to end: real headless Chromium (crawl4ai), real tsc, fake model, demo site on host:port."""
# pylint: disable=redefined-outer-name,unused-argument,use-implicit-booleaness-not-comparison
import asyncio
import os
from pathlib import Path

import pytest

from compile_check import CompilerUnavailable, compile_files, find_tsc
from config import CrawlConfig, LLMConfig, RunOptions
from llm import LLMClient
from main import run_pipeline
from utils.sqlite_store import SQLiteStorage


def _chromium_installed():
    try:
        from playwright.sync_api import sync_playwright  # pylint: disable=import-outside-toplevel
        with sync_playwright() as pw:
            return Path(pw.chromium.executable_path).exists()
    except Exception:  # driver missing or broken: treat as not installed
        return False


def _tsc_installed():
    try:
        find_tsc()
        return True
    except CompilerUnavailable:
        return False


pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not _chromium_installed(),
                       reason="run `python -m playwright install chromium` first"),
    pytest.mark.skipif(not _tsc_installed(), reason="run `npm ci` in tscheck/ first"),
]


@pytest.fixture()
def isolated_home(tmp_path, monkeypatch):
    """crawl4ai writes ~/.crawl4ai; keep it out of the real home folder."""
    if not os.getenv("PLAYWRIGHT_BROWSERS_PATH"):
        default = Path.home() / "Library" / "Caches" / "ms-playwright"
        if not default.exists():
            default = Path.home() / ".cache" / "ms-playwright"
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(default))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CRAWL4_AI_BASE_DIRECTORY", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()


def run(start_url, tmp_path, llm=None, mode="auto"):
    storage = SQLiteStorage(str(tmp_path / "pages.db"))
    options = RunOptions(output_dir=str(tmp_path / "out"), analyzer_mode=mode)
    report = asyncio.run(run_pipeline(start_url, CrawlConfig(delay_seconds=0), options,
                                      storage=storage, llm=llm))
    return report, storage


def test_fake_model_run_on_the_demo_site(demo_site_url, fake_services_url, tmp_path,
                                         isolated_home):
    llm = LLMClient(LLMConfig(api_key="fake", base_url=f"{fake_services_url}/v1", model="fake"))
    report, storage = run(demo_site_url, tmp_path, llm=llm)

    paths = [p["url"].removeprefix(demo_site_url.rstrip("/")) for p in report["crawl"]["pages"]]
    assert paths == ["/", "/about/", "/login/", "/about/team/"]
    skipped = {s["url"]: s["reason"] for s in report["crawl"]["skipped"]}
    assert skipped[f"{demo_site_url}private/"] == "disallowed by robots.txt"
    assert skipped["https://example.org/external"] == "outside host or URL patterns"
    assert len(storage.list_pages(report["run_id"])) == 4

    summary = report["summary"]
    assert summary["accepted_files_compile"] == "pass"
    rejected = {t["title"]: t["reasons"] for t in report["tests"] if t["verdict"] == "reject"}
    assert set(rejected) == {"Checkout button completes the purchase",
                             "Subscribe button can be pressed"}
    assert rejected["Checkout button completes the purchase"][0] == \
        "unknown element 'checkoutButton': not on the page"
    assert any("TS2339" in r for r in rejected["Checkout button completes the purchase"])
    assert summary["rejected"] == 2
    assert summary["accepted"] == summary["tests_generated"] - 2 > 0
    assert {s["source"] for s in report["sources"]} == {"llm"}
    assert report["llm_usage"]["calls"] == 8  # 4 pages x (generate + review)

    out = Path(report["output_dir"])
    assert (out / "qa_report.json").exists() and (out / "qa_report.md").exists()
    written = {str(p.relative_to(out)) for p in out.rglob("*.ts")}
    assert written == set(report["files"])
    sources = {rel: (out / rel).read_text() for rel in written}
    assert compile_files(sources).errors == []
    assert "checkoutButton" not in sources["tests/login.spec.ts"]


def test_rules_run_without_any_key(demo_site_url, tmp_path, isolated_home):
    report, _ = run(demo_site_url, tmp_path, llm=None)
    assert report["model"] is None and report["llm_usage"] is None
    assert report["summary"]["pages_crawled"] == 4
    assert report["summary"]["rejected"] == 0
    assert report["summary"]["accepted"] == report["summary"]["tests_generated"] > 0
    assert report["summary"]["accepted_files_compile"] == "pass"
