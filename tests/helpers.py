"""Shared helpers for building pages, rendering them and checking them."""
from analyzer import analyze_page
from generator import page_file_path, render_page_object, render_spec_file, spec_file_path
from tests.conftest import DEMO_SITE

DEMO_PAGES = {"/": "index.html", "/about/": "about/index.html",
              "/about/team/": "about/team/index.html", "/login/": "login/index.html"}


def demo_html(path):
    return (DEMO_SITE / DEMO_PAGES[path]).read_text()


def with_ids(analysis):
    for i, case in enumerate(analysis.test_cases, start=1):
        case["id"] = f"{analysis.model.slug}-{i}"
    return analysis


def render(analysis):
    """Return ({path: source}, ranges) for one analysis."""
    model = analysis.model
    spec, ranges = render_spec_file(model, analysis.test_cases)
    return {page_file_path(model): render_page_object(model), spec_file_path(model): spec}, ranges


def demo_analysis(path, base="http://127.0.0.1:8765"):
    return with_ids(analyze_page(demo_html(path), base + path, mode="rules"))


class StubLLM:
    """Returns fixed replies in order, and records the prompts it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def complete_json(self, system, user):
        self.prompts.append((system, user))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
