"""Local stand-ins for the OpenAI chat completions API and Supabase's PostgREST.

THIS IS NOT A MODEL. The fake "model" builds its replies with fixed Python
rules from the JSON in the prompt. It exists so the pipeline can run, be
timed and be tested with no API key and no network.

Scripted faults: unless --no-faults is given, the fake adds two broken test
cases to its replies, so the QA gate's reject path is exercised:
  * on a page with a form, a test that clicks "checkoutButton", an element
    that is not on the page;
  * on a page with a button outside a form, a test with no assertion.
The fake reviewer accepts every test it is shown.

Usage:
  python devtools/fake_services.py --port 8766 [--log requests.jsonl] [--no-faults]
Then set OPENAI_API_KEY=fake and OPENAI_BASE_URL=http://127.0.0.1:8766/v1
(and SUPABASE_URL=http://127.0.0.1:8766 with any SUPABASE_KEY for STORAGE=supabase).
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SAMPLE_VALUES = {"email": "tester@example.com", "password": "Secret123!", "tel": "5550100",
                 "number": "3", "url": "https://example.org", "date": "2025-06-01"}


def fake_test_cases(page, faults=True):
    elements = {e["key"]: e for e in page["elements"]}
    by_kind = {}
    for key, element in elements.items():
        by_kind.setdefault(element["kind"], []).append(key)
    goto = {"action": "goto"}
    cases = []
    for key in [k for k in by_kind.get("heading", []) if elements[k]["level"] == 1][:1]:
        cases.append({"title": "Page shows its main heading",
                      "purpose": "The page rendered the expected content.",
                      "steps": [goto, {"action": "expectVisible", "element": key},
                                {"action": "expectText", "element": key,
                                 "value": elements[key]["text"]}]})
    links = [k for k in by_kind.get("link", [])
             if not elements[k]["external"] and elements[k]["path"] != page["path"]]
    for key in links[:4]:
        where = "the menu" if elements[key]["inNav"] else "the page"
        cases.append({"title": f"Open {elements[key]['text']} from {where}",
                      "purpose": "Internal links lead to the right page.",
                      "steps": [goto, {"action": "click", "element": key},
                                {"action": "expectUrl", "value": elements[key]["path"]}]})
    for form in page["forms"]:
        steps, checks = [], []
        for key in form["fields"]:
            field = elements[key]
            if field["fieldType"] == "select":
                options = [o for o in field.get("options", []) if o != field.get("selected")]
                if options:
                    steps.append({"action": "select", "element": key, "value": options[-1]})
                    checks.append({"action": "expectValue", "element": key, "value": options[-1]})
            elif field["fieldType"] not in ("checkbox", "radio"):
                value = SAMPLE_VALUES.get(field["fieldType"], "Hello there")
                steps.append({"action": "fill", "element": key, "value": value})
                checks.append({"action": "expectValue", "element": key, "value": value})
        if steps:
            cases.append({"title": f"Form {form['index'] + 1} keeps what the user typed",
                          "steps": [goto, *steps, *checks]})
        if form["submit"] and any(elements[k]["required"] for k in form["fields"]):
            cases.append({"title": f"Form {form['index'] + 1} blocks an empty submit",
                          "steps": [goto, {"action": "click", "element": form["submit"]},
                                    {"action": "expectUrl", "value": page["path"]}]})
        if faults:
            cases.append({"title": "Checkout button completes the purchase",
                          "purpose": "SCRIPTED FAULT: checkoutButton is not on this page.",
                          "steps": [goto, {"action": "click", "element": "checkoutButton"},
                                    {"action": "expectUrl", "value": "/checkout/"}]})
    for key in [k for k in by_kind.get("button", []) if elements[k]["form"] is None]:
        cases.append({"title": f"{elements[key]['text']} button is enabled",
                      "steps": [goto, {"action": "expectEnabled", "element": key}]})
        if faults:
            cases.append({"title": f"{elements[key]['text']} button can be pressed",
                          "purpose": "SCRIPTED FAULT: no assertion.",
                          "steps": [goto, {"action": "click", "element": key}]})
    return cases


def fake_reply(messages, faults=True):
    payload = json.loads(messages[-1]["content"])
    if payload.get("task") == "generate_test_cases":
        return {"testCases": fake_test_cases(payload["page"], faults)}
    if payload.get("task") == "review_tests":
        return {"verdicts": [{"id": t["id"], "verdict": "accept",
                              "reasons": ["fake reviewer: accepted without judgement"]}
                             for t in payload["tests"]]}
    return {"error": "unknown task"}


class FakeState:
    def __init__(self, log_path=None, faults=True):
        self.rows = {}
        self.lock = threading.Lock()
        self.log_path = log_path
        self.faults = faults

    def log(self, entry):
        if self.log_path:
            with self.lock, open(self.log_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"t": time.time(), **entry}) + "\n")


def _filter_rows(rows, query):
    for column, values in query.items():
        if column in ("select", "limit", "order", "on_conflict"):
            continue
        wanted = values[0].removeprefix("eq.")
        rows = [r for r in rows if str(r.get(column)) == wanted]
    if "order" in query:
        rows = sorted(rows, key=lambda r: str(r.get(query["order"][0].split(".")[0])))
    if "limit" in query:
        rows = rows[:int(query["limit"][0])]
    return rows


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"null")

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/rest/v1/pages":
                with state.lock:
                    rows = _filter_rows(list(state.rows.values()), parse_qs(url.query))
                state.log({"svc": "supabase", "op": "select", "query": url.query,
                           "rows": len(rows)})
                return self._send(200, rows)
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            url = urlparse(self.path)
            body = self._body()
            if url.path == "/rest/v1/pages":
                rows = body if isinstance(body, list) else [body]
                with state.lock:
                    for row in rows:
                        state.rows[row["url"]] = {**state.rows.get(row["url"], {}), **row}
                state.log({"svc": "supabase", "op": "upsert", "url": rows[0].get("url")})
                return self._send(201, rows)
            if url.path.endswith("/chat/completions"):
                messages = body.get("messages", [])
                reply = fake_reply(messages, state.faults)
                state.log({"svc": "openai", "model": body.get("model"),
                           "task": json.loads(messages[-1]["content"]).get("task"),
                           "prompt_chars": sum(len(m.get("content") or "") for m in messages)})
                return self._send(200, {
                    "id": "chatcmpl-fake", "object": "chat.completion",
                    "created": int(time.time()), "model": body.get("model", "fake"),
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": json.dumps(reply)}}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                })
            return self._send(404, {"error": "not found"})

        def log_message(self, *args):
            pass

    return Handler


def start_server(port=0, log_path=None, faults=True):
    """Start in a background thread. Returns (server, base_url)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(FakeState(log_path, faults)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--log")
    parser.add_argument("--no-faults", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port),
                                 make_handler(FakeState(args.log, not args.no_faults)))
    print(f"Fake OpenAI and Supabase on http://127.0.0.1:{args.port} (not a model)")
    server.serve_forever()


if __name__ == "__main__":
    main()
