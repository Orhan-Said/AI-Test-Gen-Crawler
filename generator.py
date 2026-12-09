"""Render a page model and its test cases as Playwright TypeScript.

Each page becomes two files:
  pages/<slug>.page.ts   a page object class with one Locator per element
  tests/<slug>.spec.ts   one test per case, using the page object

All strings are written with json.dumps, which produces valid JavaScript
string literals, so text from the crawled page cannot break the syntax.
"""
import json
import re

INDENT = "  "


def js(value):
    """A JavaScript string literal for value."""
    return json.dumps(value)


def locator_code(locator, root="page"):
    if "role" in locator:
        options = []
        if locator.get("name"):
            options.append(f"name: {js(locator['name'])}, exact: true")
        if "level" in locator:
            options.append(f"level: {int(locator['level'])}")
        suffix = f", {{ {', '.join(options)} }}" if options else ""
        code = f"{root}.getByRole({js(locator['role'])}{suffix})"
    elif "label" in locator:
        code = f"{root}.getByLabel({js(locator['label'])}, {{ exact: true }})"
    elif "css" in locator:
        code = f"{root}.locator({js(locator['css'])})"
    else:
        raise ValueError(f"Unknown locator: {locator}")
    return code + (".first()" if locator.get("first") else "")


def page_file_path(model):
    return f"pages/{model.slug}.page.ts"


def spec_file_path(model):
    return f"tests/{model.slug}.spec.ts"


def render_page_object(model):
    safe_url = model.url.replace("*/", "*\\/")  # keep the doc comment closed
    lines = [
        "import type { Locator, Page } from '@playwright/test';",
        "",
        f"/** Page object for {safe_url} (generated). */",
        f"export class {model.class_name} {{",
        f"{INDENT}static readonly url = {js(model.url)};",
        f"{INDENT}readonly page: Page;",
    ]
    lines += [f"{INDENT}readonly {key}: Locator;" for key in model.elements]
    lines += ["", f"{INDENT}constructor(page: Page) {{", f"{INDENT * 2}this.page = page;"]
    lines += [f"{INDENT * 2}this.{key} = {locator_code(el['locator'])};"
              for key, el in model.elements.items()]
    lines += [
        f"{INDENT}}}",
        "",
        f"{INDENT}async goto(): Promise<void> {{",
        f"{INDENT * 2}await this.page.goto({model.class_name}.url);",
        f"{INDENT}}}",
        "}",
        "",
    ]
    return "\n".join(lines)


def url_pattern(path):
    """Regex source that matches an absolute URL with exactly this path."""
    return r"^https?://[^/]+" + re.escape(path) + r"(?:[?#]|$)"


def render_step(step, po="po"):
    action = step["action"]
    target = f"{po}.{step['element']}" if "element" in step else None
    value = js(step.get("value", ""))
    pattern = js(url_pattern(step.get("value", "/")))
    code = {
        "goto": f"await {po}.goto();",
        "click": f"await {target}.click();",
        "fill": f"await {target}.fill({value});",
        "select": f"await {target}.selectOption({value});",
        "check": f"await {target}.check();",
        "expectVisible": f"await expect({target}).toBeVisible();",
        "expectEnabled": f"await expect({target}).toBeEnabled();",
        "expectText": f"await expect({target}).toContainText({value});",
        "expectValue": f"await expect({target}).toHaveValue({value});",
        "expectCount": f"await expect({target}).toHaveCount({int(step.get('count', 0))});",
        "expectUrl": f"await expect(page).toHaveURL(new RegExp({pattern}));",
        "expectTitle": f"await expect(page).toHaveTitle({value});",
    }.get(action)
    if action == "expectAttribute":
        args = js(step["name"]) + (f", {value}" if "value" in step else "")
        code = f"await expect({target}).toHaveAttribute({args});"
    if code is None:
        raise ValueError(f"Unknown step action: {action}")
    return code


def render_test(case, class_name):
    lines = [f"{INDENT}test({js(case['title'])}, async ({{ page }}) => {{",
             f"{INDENT * 2}const po = new {class_name}(page);"]
    lines += [f"{INDENT * 2}{render_step(step)}" for step in case["steps"]]
    lines.append(f"{INDENT}}});")
    return lines


def render_spec_file(model, cases):
    """Return (source, ranges). ranges maps case id to its (first, last) line, 1-based."""
    lines = [
        "import { test, expect } from '@playwright/test';",
        f"import {{ {model.class_name} }} from '../pages/{model.slug}.page';",
        "",
        f"test.describe({js(model.class_name)}, () => {{",
    ]
    ranges = {}
    for i, case in enumerate(cases):
        if i:
            lines.append("")
        first = len(lines) + 1
        lines += render_test(case, model.class_name)
        ranges[case["id"]] = (first, len(lines))
    lines += ["});", ""]
    return "\n".join(lines), ranges
