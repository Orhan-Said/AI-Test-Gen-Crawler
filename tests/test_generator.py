# pylint: disable=redefined-outer-name,unused-argument,use-implicit-booleaness-not-comparison
import pytest

from analyzer import Analysis, PageModel
from compile_check import CompilerUnavailable, compile_files, find_tsc, parse_tsc_output
from generator import js, locator_code, render_step, url_pattern
from tests.helpers import DEMO_PAGES, demo_analysis, render, with_ids

try:
    find_tsc()
    HAVE_TSC = True
except CompilerUnavailable:
    HAVE_TSC = False
needs_tsc = pytest.mark.skipif(not HAVE_TSC, reason="run `npm ci` in tscheck/ first")


def test_locators_and_steps_render_as_playwright_calls():
    assert locator_code({"role": "link", "name": "About", "first": True}) == \
        'page.getByRole("link", { name: "About", exact: true }).first()'
    assert locator_code({"label": "Email"}) == 'page.getByLabel("Email", { exact: true })'
    assert locator_code({"css": "img:not([alt])"}) == 'page.locator("img:not([alt])")'
    assert render_step({"action": "fill", "element": "emailField", "value": "a@b.co"}) == \
        'await po.emailField.fill("a@b.co");'
    assert render_step({"action": "expectCount", "element": "images", "count": 0}) == \
        "await expect(po.images).toHaveCount(0);"
    assert render_step({"action": "expectAttribute", "element": "f", "name": "required"}) == \
        'await expect(po.f).toHaveAttribute("required");'


def test_url_pattern_matches_only_the_exact_path():
    import re  # pylint: disable=import-outside-toplevel
    root = re.compile(url_pattern("/"))
    assert root.search("http://127.0.0.1:8765/")
    assert root.search("http://127.0.0.1:8765/?q=1")
    assert not root.search("http://127.0.0.1:8765/about/")


def test_spec_file_has_one_expect_import_and_uses_the_page_object_it_imports():
    files, _ = render(demo_analysis("/about/team/"))
    spec = files["tests/about-team.spec.ts"]
    page_object = files["pages/about-team.page.ts"]
    assert spec.count("import { test, expect }") == 1
    assert "import { AboutTeamPage } from '../pages/about-team.page';" in spec
    assert "export class AboutTeamPage {" in page_object
    assert "expect" not in page_object


def test_hostile_text_is_escaped_as_string_literals():
    assert js('a"b`${x}\n</script>') == '"a\\"b`${x}\\n</script>"'


@needs_tsc
def test_every_demo_page_renders_to_typescript_that_compiles():
    files = {}
    for path in DEMO_PAGES:
        rendered, _ = render(demo_analysis(path))
        files.update(rendered)
    result = compile_files(files)
    assert result.errors == []
    assert result.files_checked == 8


@needs_tsc
def test_quotes_backticks_and_unicode_in_page_text_still_compile():
    model = PageModel(url="http://x.test/it's/", path="/it's/", title='Say "hi" `now` */',
                      class_name="ItSPage", slug="it-s", elements={
                          "mainHeading": {"kind": "heading", "level": 1, "text": "Café \\ ${x}",
                                          "locator": {"role": "heading", "name": "Café \\ ${x}",
                                                      "level": 1}}})
    cases = [{"title": 'It\'s "quoted" `x` */', "steps": [
        {"action": "goto"}, {"action": "expectTitle", "value": 'Say "hi" `now` */'},
        {"action": "expectText", "element": "mainHeading", "value": "Café \\ ${x}"}]}]
    files, _ = render(with_ids(Analysis(model=model, test_cases=cases, source="rules")))
    assert compile_files(files).errors == []


@needs_tsc
def test_compile_errors_are_reported_with_file_and_line():
    analysis = demo_analysis("/login/")
    analysis.test_cases.append({"id": "login-99", "title": "Bad", "steps": [
        {"action": "goto"}, {"action": "click", "element": "checkoutButton"}]})
    files, ranges = render(analysis)
    errors = compile_files(files).errors_for("tests/login.spec.ts")
    assert len(errors) == 1
    assert errors[0].code == "TS2339"
    assert ranges["login-99"][0] <= errors[0].line <= ranges["login-99"][1]


def test_parse_tsc_output_joins_continuation_lines():
    out = ("tests/a.spec.ts(3,5): error TS2322: Type 'x' is not assignable\n"
           "  to type 'y'.\nnoise\n")
    errors = parse_tsc_output(out)
    assert len(errors) == 1
    error = errors[0]
    assert (error.file, error.line, error.column, error.code) == ("tests/a.spec.ts", 3, 5,
                                                                  "TS2322")
    assert error.message.endswith("to type 'y'.")


def test_missing_tsc_is_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setenv("TSC_PATH", str(tmp_path / "nope"))
    with pytest.raises(CompilerUnavailable, match="COMPILE_CHECK=skip"):
        find_tsc()
