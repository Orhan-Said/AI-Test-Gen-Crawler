"""Write a run report as JSON (for tools) and Markdown (for people)."""
import json
from pathlib import Path


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_markdown(report):
    summary = report["summary"]
    reviewer = report["model"]["name"] if report["model"] else "off (local checks only)"
    lines = [
        f"# QA report for {report['start_url']}",
        "",
        f"Run `{report['run_id']}`, analyzer mode `{report['analyzer_mode']}`, "
        f"model review: {reviewer}.",
        "",
        f"- Pages crawled: {summary['pages_crawled']}",
        f"- Tests generated: {summary['tests_generated']}",
        f"- Accepted: {summary['accepted']}",
        f"- Rejected: {summary['rejected']}",
        f"- Tests inside code that compiled: {summary['compile_pass']} of "
        f"{summary['tests_generated']}",
        f"- Accepted files compile: {summary['accepted_files_compile']}",
        "",
        "| Test | Page | Verdict | Checks | Reasons |",
        "|------|------|---------|--------|---------|",
    ]
    for row in report["tests"]:
        checks = ", ".join(f"{k} {v}" for k, v in row["checks"].items())
        reasons = "; ".join(row["reasons"]) or "all checks passed"
        lines.append(f"| {_cell(row['title'])} | {_cell(row['page'])} | {row['verdict']} | "
                     f"{checks} | {_cell(reasons)} |")
    if report["crawl"]["skipped"]:
        lines += ["", "## URLs not crawled", "", "| URL | Reason |", "|-----|--------|"]
        lines += [f"| {_cell(s['url'])} | {_cell(s['reason'])} |"
                  for s in report["crawl"]["skipped"]]
    lines += ["", "## Stage timings (seconds)", "", "| Stage | Seconds |", "|-------|---------|"]
    lines += [f"| {stage} | {seconds} |" for stage, seconds in report["timings"].items()]
    return "\n".join(lines) + "\n"


def write_report(out_dir, report):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "qa_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out_dir / "qa_report.md").write_text(render_markdown(report), encoding="utf-8")
