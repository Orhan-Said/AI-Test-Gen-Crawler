import json

import pytest

from compile_check import CompileError, CompileResult
from llm import LLMError
from qa_validator import gate_page, static_rule_reasons
from tests.helpers import StubLLM, demo_analysis, render

GOTO = {"action": "goto"}


def login_model():
    return demo_analysis("/login/").model


def reasons_for(steps, title="A test"):
    return static_rule_reasons({"title": title, "steps": steps}, login_model(), set(), set())


def test_a_good_case_has_no_reasons():
    assert reasons_for([GOTO, {"action": "expectVisible", "element": "mainHeading"}]) == []


@pytest.mark.parametrize("steps,reason", [
    ([{"action": "expectVisible", "element": "mainHeading"}], "first step must open the page"),
    ([GOTO, {"action": "click", "element": "signInButton"}], "no assertion"),
    ([GOTO, {"action": "expectVisible", "element": "mainHeading"},
      {"action": "click", "element": "signInButton"}], "last step is an action"),
    ([GOTO, {"action": "click", "element": "checkoutButton"},
      {"action": "expectUrl", "value": "/x/"}], "unknown element 'checkoutButton'"),
    ([GOTO, {"action": "fill", "element": "signInButton", "value": "x"},
      {"action": "expectVisible", "element": "mainHeading"}], "not a form field"),
    ([GOTO, {"action": "select", "element": "langField", "value": "fr"},
      {"action": "expectValue", "element": "langField", "value": "fr"}], "not an option"),
    ([GOTO, {"action": "fill", "element": "emailField", "value": "  "},
      {"action": "expectVisible", "element": "mainHeading"}], "empty value"),
    ([GOTO, {"action": "expectUrl", "value": "https://evil.test/"}], "must be a path"),
    ([GOTO, {"action": "fly"}], "schema:"),
])
def test_static_rules_reject_bad_cases(steps, reason):
    reasons = reasons_for(steps)
    assert any(reason in r for r in reasons), reasons


def test_clicking_an_external_link_is_rejected():
    model = demo_analysis("/").model
    case = {"title": "Leave", "steps": [GOTO, {"action": "click", "element": "externalLinkLink"},
                                        {"action": "expectUrl", "value": "/external"}]}
    assert "clicking 'externalLinkLink' leaves the site under test" in \
        static_rule_reasons(case, model, set(), set())


def gate_tests(analysis):
    files, ranges = render(analysis)
    model = analysis.model
    return [{**case, "range": ranges[case["id"]], "code": "",
             "spec_path": f"tests/{model.slug}.spec.ts",
             "page_path": f"pages/{model.slug}.page.ts"} for case in analysis.test_cases], files


def test_local_gate_accepts_good_cases_and_rejects_duplicates():
    analysis = demo_analysis("/login/")
    analysis.test_cases.append({**analysis.test_cases[0], "id": "login-7"})
    tests, _ = gate_tests(analysis)
    decided = gate_page(analysis.model, tests, CompileResult(), llm=None)
    assert [d["verdict"] for d in decided] == ["accept"] * 6 + ["reject"]
    assert decided[-1]["reasons"] == ["duplicate title on this page",
                                      "duplicate of another test on this page"]
    assert decided[0]["checks"] == {"static": "pass", "compile": "pass", "model": "not run"}


def test_compile_errors_reject_only_the_test_they_fall_in_unless_shared():
    analysis = demo_analysis("/login/")
    tests, _ = gate_tests(analysis)
    inside = tests[2]["range"][0] + 1
    result = CompileResult(errors=[CompileError("tests/login.spec.ts", inside, 1, "TS2339", "x")])
    decided = gate_page(analysis.model, tests, result)
    assert [d["verdict"] for d in decided].count("reject") == 1
    assert decided[2]["reasons"] == [f"compile: TS2339 line {inside}: x"]

    shared = CompileResult(errors=[CompileError("pages/login.page.ts", 3, 1, "TS1005", "y")])
    assert all(d["verdict"] == "reject" for d in gate_page(analysis.model, tests, shared))


def test_skipped_compile_check_is_reported_as_skipped():
    analysis = demo_analysis("/about/team/")
    tests, _ = gate_tests(analysis)
    decided = gate_page(analysis.model, tests, compile_result=None)
    assert {d["checks"]["compile"] for d in decided} == {"skipped"}
    assert {d["verdict"] for d in decided} == {"accept"}


def test_model_verdicts_gate_each_test():
    analysis = demo_analysis("/about/team/")
    tests, _ = gate_tests(analysis)
    ids = [t["id"] for t in tests]
    llm = StubLLM({"verdicts": [
        {"id": ids[0], "verdict": "accept", "reasons": []},
        {"id": ids[1], "verdict": "reject", "reasons": ["only checks the heading exists"]},
        {"id": ids[2], "verdict": "accept", "reasons": ["follows a real link"]},
    ]})
    decided = gate_page(analysis.model, tests, CompileResult(), llm=llm)
    assert [d["verdict"] for d in decided] == ["accept", "reject", "accept"]
    assert decided[1]["reasons"] == ["model: only checks the heading exists"]
    assert decided[1]["checks"]["model"] == "reject"
    sent = json.loads(llm.prompts[0][1])
    assert sent["task"] == "review_tests" and [t["id"] for t in sent["tests"]] == ids


def test_tests_that_fail_local_checks_are_not_sent_to_the_model():
    analysis = demo_analysis("/about/team/")
    analysis.test_cases.append({"id": "about-team-4", "title": "No check", "steps": [GOTO]})
    tests, _ = gate_tests(analysis)
    llm = StubLLM({"verdicts": [{"id": t["id"], "verdict": "accept", "reasons": []}
                                for t in tests[:3]]})
    decided = gate_page(analysis.model, tests, CompileResult(), llm=llm)
    assert len(json.loads(llm.prompts[0][1])["tests"]) == 3
    assert decided[3]["checks"]["model"] == "not run"


@pytest.mark.parametrize("reply", [
    {"verdicts": [{"id": "about-team-1", "verdict": "maybe", "reasons": []}]},
    {"feedback": "Looks good to me."},
    LLMError("connection refused"),
])
def test_unusable_model_reply_closes_the_gate(reply):
    analysis = demo_analysis("/about/team/")
    tests, _ = gate_tests(analysis)
    decided = gate_page(analysis.model, tests, CompileResult(), llm=StubLLM(reply))
    assert {d["verdict"] for d in decided} == {"reject"}
    assert all("model review failed, gate closed" in d["reasons"][0] for d in decided)
    assert {d["checks"]["model"] for d in decided} == {"error"}


def test_a_test_the_model_skipped_is_rejected():
    analysis = demo_analysis("/about/team/")
    tests, _ = gate_tests(analysis)
    llm = StubLLM({"verdicts": [{"id": tests[0]["id"], "verdict": "accept", "reasons": []}]})
    decided = gate_page(analysis.model, tests, CompileResult(), llm=llm)
    assert [d["verdict"] for d in decided] == ["accept", "reject", "reject"]
    assert decided[1]["reasons"] == ["model: model gave no verdict"]
