import json

import pytest

from analyzer import analyze_page, extract_page_model, names_for_url, sample_value
from llm import LLMError
from tests.helpers import StubLLM, demo_html

LOGIN = "http://127.0.0.1:8765/login/"


def test_login_page_model_lists_fields_by_label_and_the_submit_button():
    model = extract_page_model(demo_html("/login/"), LOGIN)
    assert model.class_name == "LoginPage" and model.slug == "login"
    assert model.elements["emailField"]["locator"] == {"label": "Email"}
    assert model.elements["passwordField"]["minlength"] == "8"
    assert model.elements["langField"]["options"] == ["en", "az"]
    assert model.elements["langField"]["selected"] == "en"
    # The old analyzer passed CSS selectors to find_all and found 0 buttons here.
    assert model.elements["signInButton"] == {
        "kind": "button", "text": "Sign in", "type": "submit", "form": 0, "disabled": False,
        "locator": {"role": "button", "name": "Sign in"}}
    assert model.forms == [{"index": 0, "action": "/session", "method": "post",
                            "fields": ["emailField", "passwordField", "langField"],
                            "submit": "signInButton"}]


def test_home_page_model_marks_external_links_and_images_without_alt():
    model = extract_page_model(demo_html("/"), "http://127.0.0.1:8765/")
    assert model.elements["externalLinkLink"]["external"] is True
    assert model.elements["aboutLink"]["inNav"] is True
    assert model.elements["imagesWithoutAlt"]["count"] == 1
    assert model.elements["mainNav"]["locator"] == {"role": "navigation", "name": "Main"}


@pytest.mark.parametrize("url,class_name,slug", [
    ("https://example.com", "HomePage", "home"),
    ("https://example.com/", "HomePage", "home"),
    ("https://example.com/about/team/", "AboutTeamPage", "about-team"),
    ("https://example.com/2024/my-post.html", "P2024MyPostHtmlPage", "2024-my-post-html"),
])
def test_class_names_are_valid_typescript_identifiers(url, class_name, slug):
    assert names_for_url(url) == (class_name, slug)


def test_sample_values_respect_length_limits():
    assert sample_value({"fieldType": "password", "minlength": "12"}) == "Passw0rd!xxx"
    assert sample_value({"fieldType": "text", "maxlength": "4"}) == "Samp"
    assert sample_value({"fieldType": "email"}) == "qa@example.com"


def test_rules_mode_builds_cases_for_each_element_kind():
    analysis = analyze_page(demo_html("/login/"), LOGIN, mode="rules")
    assert analysis.source == "rules"
    titles = [c["title"] for c in analysis.test_cases]
    assert titles == ["Page title is Log in", "Main heading Log in is visible",
                      "Main navigation is visible", "Link Home opens /",
                      "Form 1 fields accept input",
                      "Form 1 does not submit with empty required fields"]
    fill_case = analysis.test_cases[4]
    password_step = {"action": "fill", "element": "passwordField", "value": "Passw0rd!"}
    assert password_step in fill_case["steps"]
    assert {"action": "select", "element": "langField", "value": "az"} in fill_case["steps"]


VALID_REPLY = {"testCases": [{"title": "Email field takes an address", "steps": [
    {"action": "goto"}, {"action": "fill", "element": "emailField", "value": "a@b.co"},
    {"action": "expectValue", "element": "emailField", "value": "a@b.co"}]}]}


def test_llm_mode_uses_the_model_cases_and_sends_the_page_model():
    llm = StubLLM(VALID_REPLY)
    analysis = analyze_page(demo_html("/login/"), LOGIN, llm=llm, mode="auto")
    assert analysis.source == "llm"
    assert analysis.test_cases == VALID_REPLY["testCases"]
    payload = json.loads(llm.prompts[0][1])
    assert payload["task"] == "generate_test_cases"
    assert "emailField" in [e["key"] for e in payload["page"]["elements"]]
    assert "<html" not in llm.prompts[0][1]  # the page model is sent, not the raw HTML


@pytest.mark.parametrize("reply", [
    {"testCases": [{"title": "x", "steps": []}]},
    {"cases": []},
    LLMError("timeout"),
])
def test_llm_mode_falls_back_to_rules_when_the_reply_is_unusable(reply):
    analysis = analyze_page(demo_html("/login/"), LOGIN, llm=StubLLM(reply), mode="llm")
    assert analysis.source == "rules"
    assert analysis.note.startswith("model reply unusable, rules used")
    assert len(analysis.test_cases) == 6


def test_llm_mode_without_a_client_is_an_error_and_auto_uses_rules():
    with pytest.raises(ValueError):
        analyze_page(demo_html("/"), "http://x.test/", llm=None, mode="llm")
    assert analyze_page(demo_html("/"), "http://x.test/", llm=None).source == "rules"


def test_empty_html_is_rejected():
    with pytest.raises(ValueError):
        extract_page_model("", "http://x.test/")
