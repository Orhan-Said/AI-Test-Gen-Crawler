# pylint: disable=redefined-outer-name,unused-argument,use-implicit-booleaness-not-comparison
import time

import pytest
from fastapi.testclient import TestClient

import api
from tests.conftest import DictFetcher, page


def site():
    return {"http://site.test/": page("Home", "/a/"), "http://site.test/a/": page("A", "/")}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("COMPILE_CHECK", "skip")
    monkeypatch.setenv("CRAWL_RESPECT_ROBOTS", "false")
    monkeypatch.setenv("CRAWL_DELAY_SECONDS", "0")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, http://127.0.0.1:3100")
    app = api.create_app(storage_factory=lambda: None, llm_factory=lambda: None,
                         fetcher=DictFetcher(site()))
    with TestClient(app) as test_client:
        yield test_client


def wait_for(client, run_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = client.get(f"/status/{run_id}").json()
        if status["state"] in ("done", "failed"):
            return status
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_crawl_status_and_results(client):
    response = client.post("/crawl", json={"url": "http://site.test/", "max_pages": 5})
    assert response.status_code == 202
    body = response.json()
    assert body["status_url"] == f"/status/{body['run_id']}"
    status = wait_for(client, body["run_id"])
    assert status["state"] == "done", status
    assert status["stage"] == "done"
    assert status["summary"]["pages_crawled"] == 2
    results = client.get(body["results_url"]).json()
    assert results["summary"]["tests_generated"] == len(results["tests"]) > 0
    assert {t["verdict"] for t in results["tests"]} == {"accept"}
    assert [r["run_id"] for r in client.get("/runs").json()] == [body["run_id"]]


def test_bad_requests_are_rejected(client):
    assert client.post("/crawl", json={"url": "ftp://x"}).status_code == 422
    assert client.post("/crawl", json={"url": "http://x.test/", "max_pages": 0}).status_code == 422
    bad_pattern = client.post("/crawl", json={"url": "http://x.test/", "include_patterns": ["("]})
    assert bad_pattern.status_code == 422
    assert client.get("/status/nope").status_code == 404
    assert client.get("/results/nope").status_code == 404


def test_llm_mode_without_key_fails_the_run_with_a_message(client):
    run_id = client.post("/crawl", json={"url": "http://site.test/",
                                         "analyzer_mode": "llm"}).json()["run_id"]
    status = wait_for(client, run_id)
    assert status["state"] == "failed"
    assert "OPENAI_API_KEY" in status["error"]
    assert client.get(f"/results/{run_id}").status_code == 409


def test_cors_origins_come_from_the_environment(client):
    allowed = client.options("/crawl", headers={"Origin": "http://127.0.0.1:3100",
                                                "Access-Control-Request-Method": "POST"})
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:3100"
    denied = client.options("/crawl", headers={"Origin": "http://evil.test",
                                               "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in denied.headers
