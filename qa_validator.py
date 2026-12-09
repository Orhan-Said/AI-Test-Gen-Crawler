"""QA gate: every generated test is accepted or rejected, with reasons.

A test is accepted only when all checks that ran say yes:

1. schema: the test case matches schemas.TEST_CASE_SCHEMA.
2. static rules (static_rule_reasons): deterministic checks, no network.
3. compile: tsc reports no error inside the test, and none in the page
   object or the file header (those reject every test of the page).
4. model review (optional): an OpenAI-compatible model returns a JSON
   verdict per test, checked against schemas.VERDICTS_REPLY_SCHEMA. If the
   call fails or the reply does not match, every test of that page is
   rejected (the gate fails closed).

Without an API key, checks 1 to 3 still gate.
"""
import json
import logging

from llm import LLMError
from schemas import ASSERTIONS, TEST_CASE_SCHEMA, VERDICTS_REPLY_SCHEMA, schema_errors

logger = logging.getLogger(__name__)


def static_rule_reasons(case, model, seen_titles, seen_steps):
    """Return reasons to reject one test case, or an empty list.

    seen_titles and seen_steps hold earlier accepted-so-far cases of the same
    page, to catch duplicates. They are updated by the caller.
    """
    as_written = {k: case[k] for k in ("title", "purpose", "steps") if k in case}
    reasons = [f"schema: {e}" for e in schema_errors(as_written, TEST_CASE_SCHEMA)]
    if reasons:
        return reasons
    steps = case["steps"]
    if steps[0]["action"] != "goto":
        reasons.append("first step must open the page (goto)")
    if not any(s["action"] in ASSERTIONS for s in steps):
        reasons.append("no assertion: a test needs at least one expect step")
    if steps[-1]["action"] not in ASSERTIONS:
        reasons.append("last step is an action with nothing checked after it")
    for step in steps:
        key = step.get("element")
        if key is None:
            continue
        element = model.elements.get(key)
        if element is None:
            reasons.append(f"unknown element '{key}': not on the page")
            continue
        if step["action"] in ("fill", "select") and element["kind"] != "field":
            reasons.append(f"'{key}' is a {element['kind']}, not a form field")
        if step["action"] == "select" and step["value"] not in element.get("options", []):
            reasons.append(f"'{step['value']}' is not an option of '{key}'")
        if step["action"] in ("fill", "select") and not step["value"].strip():
            reasons.append(f"empty value for '{key}'")
        if step["action"] == "click" and element.get("external"):
            reasons.append(f"clicking '{key}' leaves the site under test")
    for step in steps:
        if step["action"] == "expectUrl" and not step["value"].startswith("/"):
            reasons.append("expectUrl value must be a path starting with /")
    if case["title"].strip().lower() in seen_titles:
        reasons.append("duplicate title on this page")
    if json.dumps(steps, sort_keys=True) in seen_steps:
        reasons.append("duplicate of another test on this page")
    return reasons


def compile_reasons(case_range, all_ranges, spec_path, page_path, compile_result):
    """tsc errors that reject one test: errors inside its lines, plus errors in
    shared code (the spec file outside every test, or the page object)."""
    if compile_result is None:
        return []
    first, last = case_range

    def shared(line):
        return not any(a <= line <= b for a, b in all_ranges)

    reasons = [f"compile: {e.code} line {e.line}: {e.message}"
               for e in compile_result.errors_for(spec_path)
               if first <= e.line <= last or shared(e.line)]
    reasons += [f"compile (page object): {e.code} line {e.line}: {e.message}"
                for e in compile_result.errors_for(page_path)]
    return reasons


QA_SYSTEM_PROMPT = """You review generated Playwright tests before they are committed. \
For each test decide accept or reject.

Reject a test when: it does not check anything a user would notice; its \
assertion cannot fail; it depends on data the page does not show; it \
duplicates another test; or its steps do not fit the page model.

Reply with one JSON object:
{"verdicts": [{"id": TEST_ID, "verdict": "accept" | "reject", "reasons": [string, ...]}]}
Give exactly one verdict per test id. Give at least one reason for a reject."""


def model_verdicts(model, tests, llm):
    """Ask the model for a verdict per test. Returns {id: (verdict, reasons)}.

    Raises LLMError when the call fails or the reply does not match the schema.
    """
    payload = {
        "task": "review_tests",
        "page": model.summary(),
        "tests": [{"id": t["id"], "title": t["title"], "steps": t["steps"], "code": t["code"]}
                  for t in tests],
    }
    reply = llm.complete_json(QA_SYSTEM_PROMPT, json.dumps(payload, indent=1))
    errors = schema_errors(reply, VERDICTS_REPLY_SCHEMA)
    if errors:
        raise LLMError("verdict reply does not match the schema: " + "; ".join(errors[:3]))
    verdicts = {}
    for item in reply["verdicts"]:
        if item["id"] in verdicts:
            raise LLMError(f"two verdicts for test {item['id']}")
        verdicts[item["id"]] = (item["verdict"], item["reasons"])
    return verdicts


def gate_page(model, tests, compile_result, llm=None):
    """Decide every test of one page.

    Args:
        model: the PageModel.
        tests: list of dicts with id, title, steps, code, range, spec_path, page_path.
        compile_result: CompileResult, or None when the compile check was skipped.
        llm: LLMClient, or None for the local checks only.

    Returns:
        list of dicts: id, title, verdict, reasons, checks.
    """
    seen_titles, seen_steps = set(), set()
    all_ranges = [t["range"] for t in tests]
    decided = []
    for test in tests:
        static = static_rule_reasons(test, model, seen_titles, seen_steps)
        compiled = compile_reasons(test["range"], all_ranges, test["spec_path"],
                                   test["page_path"], compile_result)
        if not static:
            seen_titles.add(test["title"].strip().lower())
            seen_steps.add(json.dumps(test["steps"], sort_keys=True))
        decided.append({
            "id": test["id"], "title": test["title"],
            "checks": {
                "static": "fail" if static else "pass",
                "compile": "skipped" if compile_result is None else (
                    "fail" if compiled else "pass"),
                "model": "not run",
            },
            "reasons": static + compiled,
        })

    if llm is not None:
        locally_ok = [t for t, d in zip(tests, decided) if not d["reasons"]]
        try:
            verdicts = model_verdicts(model, locally_ok, llm) if locally_ok else {}
            for d in decided:
                if d["reasons"]:
                    continue
                verdict, reasons = verdicts.get(d["id"], ("reject", ["model gave no verdict"]))
                d["checks"]["model"] = verdict
                if verdict == "reject":
                    d["reasons"] += [f"model: {r}" for r in reasons] or ["model: rejected"]
        except LLMError as error:
            logger.warning("Model review failed for %s: %s", model.url, error)
            for d in decided:
                if not d["reasons"]:
                    d["checks"]["model"] = "error"
                    d["reasons"].append(f"model review failed, gate closed: {error}")

    for d in decided:
        d["verdict"] = "reject" if d["reasons"] else "accept"
    return decided
