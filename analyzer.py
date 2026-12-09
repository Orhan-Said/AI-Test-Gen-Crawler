"""Turn a page's HTML into a page model and a list of test cases.

The page model lists the elements a test can use (navigation, headings,
links, buttons, form fields, images), each with a key and a Playwright
locator. Test cases come from one of two sources:

* rules: fixed rules over the page model (always available, no network).
* llm: an OpenAI-compatible model gets the page model as JSON and writes
  cases in the same step format. Its reply is checked against
  schemas.TEST_CASES_REPLY_SCHEMA. If the call fails or the reply does not
  match, the rules are used for that page and the reason is recorded.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from llm import LLMError
from schemas import TEST_CASES_REPLY_SCHEMA, schema_errors

logger = logging.getLogger(__name__)

MAX_LINKS = 15
MAX_SUBHEADINGS = 5
MAX_LINK_TESTS = 5
RESERVED_KEYS = {"page", "url", "goto", "constructor"}
TEXT_INPUT_TYPES = {"text", "email", "password", "search", "tel", "url", "number", "date"}
SKIPPED_INPUT_TYPES = {"hidden", "submit", "button", "reset", "image", "file"}


@dataclass
class PageModel:
    url: str
    path: str
    title: str
    class_name: str
    slug: str
    elements: dict = field(default_factory=dict)
    forms: list = field(default_factory=list)

    def summary(self):
        """The page model as sent to the model and stored in reports."""
        return {
            "url": self.url,
            "path": self.path,
            "title": self.title,
            "elements": [{"key": key, **{k: v for k, v in el.items() if k != "locator"}}
                         for key, el in self.elements.items()],
            "forms": self.forms,
        }


@dataclass
class Analysis:
    model: PageModel
    test_cases: list
    source: str          # "rules" or "llm"
    note: str = ""       # why the rules were used in llm mode, if they were


def _words(text):
    return re.findall(r"[A-Za-z0-9]+", text or "")


def pascal_case(text, fallback):
    words = _words(text)[:6] or [fallback]
    name = "".join(w[:1].upper() + w[1:].lower() for w in words)
    return name if name[0].isalpha() else f"P{name}"


def names_for_url(url):
    """Class name and file slug from the URL path: /about/team/ -> AboutTeamPage, about-team."""
    segments = [s for s in urlsplit(url).path.split("/") if s]
    words = _words(" ".join(segments))
    if not words:
        return "HomePage", "home"
    return pascal_case(" ".join(words), "Home") + "Page", "-".join(w.lower() for w in words)


class _KeyMaker:
    def __init__(self):
        self.used = set()

    def make(self, text, suffix, fallback):
        words = _words(text)[:4] or [fallback]
        key = words[0].lower() + "".join(w[:1].upper() + w[1:].lower() for w in words[1:]) + suffix
        if key[0].isdigit():
            key = f"n{key}"
        if key in RESERVED_KEYS:
            key = f"{key}Element"
        base, n = key, 2
        while key in self.used:
            key, n = f"{base}{n}", n + 1
        self.used.add(key)
        return key


def _text(tag):
    return " ".join(tag.get_text(" ", strip=True).split())


def _field_label(soup, control):
    control_id = control.get("id")
    if control_id:
        label = soup.find("label", attrs={"for": control_id})
        if label and _text(label):
            return _text(label)
    parent = control.find_parent("label")
    if parent:
        own = _text(parent)
        if own:
            return own
    return (control.get("aria-label") or "").strip()


def _css_attr(name, value):
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'[{name}="{escaped}"]'


def extract_page_model(html, url):
    """Read the elements a test can target from the HTML of one page."""
    if not html or not isinstance(html, str):
        raise ValueError("Empty or invalid HTML")
    soup = BeautifulSoup(html, "html.parser")
    class_name, slug = names_for_url(url)
    title = _text(soup.title) if soup.title else ""
    keys = _KeyMaker()
    elements = {}
    host = urlsplit(url).netloc

    nav = soup.find("nav")
    if nav:
        aria = (nav.get("aria-label") or "").strip()
        locator = {"role": "navigation", "name": aria} if aria else {"css": "nav", "first": True}
        elements[keys.make("main nav", "", "nav")] = {"kind": "navigation", "locator": locator}

    h1 = next((h for h in soup.find_all("h1") if _text(h)), None)
    if h1:
        elements[keys.make("main", "Heading", "main")] = {
            "kind": "heading", "level": 1, "text": _text(h1),
            "locator": {"role": "heading", "name": _text(h1), "level": 1}}
    for h2 in [h for h in soup.find_all("h2") if _text(h)][:MAX_SUBHEADINGS]:
        elements[keys.make(_text(h2), "Heading", "section")] = {
            "kind": "heading", "level": 2, "text": _text(h2),
            "locator": {"role": "heading", "name": _text(h2), "level": 2}}

    seen_links = set()
    nav_anchor_ids = {id(a) for a in nav.find_all("a")} if nav else set()
    for anchor in soup.find_all("a", href=True):
        name = _text(anchor) or (anchor.get("aria-label") or "").strip()
        href = urljoin(url, anchor["href"].strip())
        parts = urlsplit(href)
        if not name or parts.scheme not in ("http", "https") or name in seen_links:
            continue
        seen_links.add(name)
        elements[keys.make(name, "Link", "link")] = {
            "kind": "link", "text": name, "href": href, "path": parts.path or "/",
            "external": parts.netloc != host, "inNav": id(anchor) in nav_anchor_ids,
            "locator": {"role": "link", "name": name, "first": True}}
        if len(seen_links) >= MAX_LINKS:
            break

    forms = []
    for index, form in enumerate(soup.find_all("form")):
        form_info = {"index": index, "action": form.get("action", ""),
                     "method": (form.get("method") or "get").lower(), "fields": [], "submit": None}
        for control in form.find_all(["input", "select", "textarea"]):
            ftype = control.get("type", "text").lower() if control.name == "input" else control.name
            if ftype in SKIPPED_INPUT_TYPES:
                continue
            label = _field_label(soup, control)
            if label:
                locator = {"label": label}
            elif control.get("name"):
                locator = {"css": _css_attr("name", control["name"]), "first": True}
            else:
                continue
            element = {"kind": "field", "fieldType": ftype, "label": label,
                       "name": control.get("name", ""), "required": control.has_attr("required"),
                       "form": index, "locator": locator}
            for attr in ("minlength", "maxlength", "min", "max", "pattern", "placeholder"):
                if control.get(attr):
                    element[attr] = control[attr]
            if control.name == "select":
                element["options"] = [o.get("value", _text(o)) for o in control.find_all("option")]
                selected = control.find("option", selected=True)
                element["selected"] = selected.get("value", _text(selected)) if selected else None
            key = keys.make(label or control.get("name", ""), "Field", "field")
            elements[key] = element
            form_info["fields"].append(key)
        forms.append(form_info)

    for button in soup.find_all(["button", "input"]):
        clickable_input = button.get("type", "").lower() in ("submit", "button", "reset")
        if button.name == "input" and not clickable_input:
            continue
        btype = (button.get("type") or ("submit" if button.name == "button" else "")).lower()
        name = (_text(button) if button.name == "button" else button.get("value", "")).strip()
        name = name or (button.get("aria-label") or "").strip()
        if not name:
            continue
        parent_form = button.find_parent("form")
        form_index = soup.find_all("form").index(parent_form) if parent_form else None
        key = keys.make(name, "Button", "button")
        elements[key] = {"kind": "button", "text": name, "type": btype, "form": form_index,
                         "disabled": button.has_attr("disabled"),
                         "locator": {"role": "button", "name": name}}
        if form_index is not None and btype == "submit" and forms[form_index]["submit"] is None:
            forms[form_index]["submit"] = key

    images = soup.find_all("img")
    if images:
        elements[keys.make("images", "", "images")] = {
            "kind": "images", "count": len(images), "locator": {"css": "img"}}
        elements[keys.make("images without alt", "", "images")] = {
            "kind": "imagesWithoutAlt", "count": sum(1 for i in images if not i.has_attr("alt")),
            "locator": {"css": "img:not([alt])"}}

    return PageModel(url=url, path=urlsplit(url).path or "/", title=title,
                     class_name=class_name, slug=slug, elements=elements, forms=forms)


def sample_value(element):
    """A plausible value for a form field, within its length limits."""
    ftype = element.get("fieldType", "text")
    value = {
        "email": "qa@example.com", "password": "Passw0rd!", "tel": "5551234567",
        "url": "https://example.com", "date": "2025-01-01", "search": "test",
        "number": str(element.get("min") or "1"),
    }.get(ftype, "Sample text")
    min_len = int(element["minlength"]) if str(element.get("minlength", "")).isdigit() else 0
    max_len = int(element["maxlength"]) if str(element.get("maxlength", "")).isdigit() else 0
    if len(value) < min_len:
        value = value + "x" * (min_len - len(value))
    if max_len and len(value) > max_len:
        value = value[:max_len]
    return value


def rule_test_cases(model):
    """Test cases from fixed rules over the page model."""
    els = model.elements
    by_kind = {}
    for key, el in els.items():
        by_kind.setdefault(el["kind"], []).append(key)
    goto = {"action": "goto"}
    cases = []

    if model.title:
        cases.append({"title": f"Page title is {model.title}",
                      "steps": [goto, {"action": "expectTitle", "value": model.title}]})
    for key in by_kind.get("heading", [])[:1]:
        cases.append({"title": f"Main heading {els[key]['text']} is visible",
                      "steps": [goto, {"action": "expectVisible", "element": key}]})
    for key in by_kind.get("navigation", []):
        cases.append({"title": "Main navigation is visible",
                      "steps": [goto, {"action": "expectVisible", "element": key}]})

    links = [k for k in by_kind.get("link", [])
             if not els[k]["external"] and els[k]["path"] != model.path]
    links.sort(key=lambda k: not els[k]["inNav"])
    for key in links[:MAX_LINK_TESTS]:
        cases.append({"title": f"Link {els[key]['text']} opens {els[key]['path']}",
                      "steps": [goto, {"action": "click", "element": key},
                                {"action": "expectUrl", "value": els[key]["path"]}]})

    for key in by_kind.get("imagesWithoutAlt", []):
        cases.append({"title": "Every image has alt text",
                      "steps": [goto, {"action": "expectCount", "element": key, "count": 0}]})

    for key in by_kind.get("button", []):
        button = els[key]
        if button["form"] is not None:
            continue
        steps = [goto, {"action": "expectVisible", "element": key}]
        if not button["disabled"]:
            steps.append({"action": "expectEnabled", "element": key})
        cases.append({"title": f"Button {button['text']} is visible", "steps": steps})

    for form in model.forms:
        cases.extend(_form_cases(model, form))
    return cases


def _form_cases(model, form):
    els = model.elements
    label = f"Form {form['index'] + 1}"
    fill_steps, checks, required = [], [], []
    for key in form["fields"]:
        el = els[key]
        if el["fieldType"] == "select":
            options = [o for o in el.get("options", []) if o and o != el.get("selected")]
            if options:
                fill_steps.append({"action": "select", "element": key, "value": options[0]})
                checks.append({"action": "expectValue", "element": key, "value": options[0]})
        elif el["fieldType"] in TEXT_INPUT_TYPES or el["fieldType"] == "textarea":
            value = sample_value(el)
            fill_steps.append({"action": "fill", "element": key, "value": value})
            checks.append({"action": "expectValue", "element": key, "value": value})
        if el["required"]:
            required.append(key)

    cases = []
    if fill_steps:
        cases.append({"title": f"{label} fields accept input",
                      "steps": [{"action": "goto"}, *fill_steps, *checks]})
    if required and form["submit"]:
        cases.append({
            "title": f"{label} does not submit with empty required fields",
            "steps": [{"action": "goto"},
                      *({"action": "expectAttribute", "element": k, "name": "required"}
                        for k in required),
                      {"action": "click", "element": form["submit"]},
                      {"action": "expectUrl", "value": model.path}]})
    return cases


ANALYZER_SYSTEM_PROMPT = """You are a senior QA engineer. You write Playwright end-to-end \
test cases for one web page, using only the elements listed in the page model you are given.

Reply with one JSON object: {"testCases": [ ... ]}. Each test case is
{"title": string, "purpose": string, "steps": [step, ...]}.

Allowed steps (use element keys exactly as given):
  {"action": "goto"}                                   open the page; always the first step
  {"action": "click", "element": KEY}
  {"action": "fill", "element": KEY, "value": TEXT}
  {"action": "select", "element": KEY, "value": OPTION_VALUE}
  {"action": "check", "element": KEY}
  {"action": "expectVisible", "element": KEY}
  {"action": "expectEnabled", "element": KEY}
  {"action": "expectText", "element": KEY, "value": TEXT}
  {"action": "expectValue", "element": KEY, "value": TEXT}
  {"action": "expectAttribute", "element": KEY, "name": ATTR}
  {"action": "expectCount", "element": KEY, "count": N}
  {"action": "expectUrl", "value": PATH}               URL path after an action
  {"action": "expectTitle", "value": TEXT}

Rules: every test starts with goto and ends with at least one expect step.
Do not follow links to other hosts. Prefer tests that a user of this page
would care about: navigation, forms and their validation, key content.
Write at most 8 test cases."""


def llm_test_cases(model, llm):
    """Ask the model for test cases. Raises LLMError when the reply is unusable."""
    user = json.dumps({"task": "generate_test_cases", "page": model.summary()}, indent=1)
    reply = llm.complete_json(ANALYZER_SYSTEM_PROMPT, user)
    errors = schema_errors(reply, TEST_CASES_REPLY_SCHEMA)
    if errors:
        raise LLMError("reply does not match the test case schema: " + "; ".join(errors[:3]))
    return reply["testCases"]


def analyze_page(html, url, llm=None, mode="auto"):
    """Build the page model and test cases for one page.

    mode: "rules", "llm", or "auto" (llm when a client is given, else rules).
    In llm mode without a client this raises ValueError.
    """
    model = extract_page_model(html, url)
    use_llm = mode == "llm" or (mode == "auto" and llm is not None)
    if not use_llm:
        return Analysis(model=model, test_cases=rule_test_cases(model), source="rules")
    if llm is None:
        raise ValueError("ANALYZER_MODE=llm needs OPENAI_API_KEY")
    try:
        return Analysis(model=model, test_cases=llm_test_cases(model, llm), source="llm")
    except LLMError as error:
        logger.warning("Model test cases unusable for %s, using rules: %s", url, error)
        return Analysis(model=model, test_cases=rule_test_cases(model), source="rules",
                        note=f"model reply unusable, rules used: {error}")
