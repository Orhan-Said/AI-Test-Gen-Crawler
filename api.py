"""HTTP API for starting runs and reading their status and results.

Run with: uvicorn api:app --port 8000

Run state is kept in memory, so it is lost when the server restarts. The
report files under OUTPUT_DIR stay on disk. The API makes the server's
browser open any URL it is given: run it on your own machine or network,
not on the public internet.
"""
import asyncio
import os
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

from config import CrawlConfig, RunOptions
from llm import LLMClient
from main import run_pipeline
from utils.storage import get_storage

load_dotenv()


class CrawlRequest(BaseModel):
    url: str
    max_depth: int | None = Field(None, ge=0, le=10)
    max_pages: int | None = Field(None, ge=1, le=500)
    delay_seconds: float | None = Field(None, ge=0, le=60)
    include_patterns: list[str] | None = None
    exclude_patterns: list[str] | None = None
    same_host: bool | None = None
    respect_robots: bool | None = None
    analyzer_mode: Literal["auto", "llm", "rules"] | None = None
    push: bool | None = None

    @field_validator("url")
    @classmethod
    def http_url(cls, value):
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("url must be an absolute http or https URL")
        return value.strip()


def _now():
    return datetime.now(timezone.utc).isoformat()


def cors_origins():
    raw = os.getenv("CORS_ORIGINS", "http://localhost:3000")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(storage_factory=get_storage, llm_factory=LLMClient.from_env, fetcher=None):
    """Build the app. Tests pass their own factories and a fake fetcher."""
    application = FastAPI(title="AI Test Gen Crawler API")
    application.add_middleware(CORSMiddleware, allow_origins=cors_origins(),
                               allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    runs, reports, tasks = {}, {}, set()
    shared = {}

    def storage():
        if "storage" not in shared:
            shared["storage"] = storage_factory()
        return shared["storage"]

    async def execute(run_id, request, crawl_config, options):
        state = runs[run_id]

        def on_progress(stage, info):
            state["stage"] = stage
            state["summary"].update(info)

        state["state"] = "running"
        try:
            report = await run_pipeline(request.url, crawl_config, options, storage=storage(),
                                        llm=llm_factory(), on_progress=on_progress,
                                        run_id=run_id, fetcher=fetcher)
            reports[run_id] = report
            state.update(state="done", summary=report["summary"], timings=report["timings"])
        except Exception as error:  # reported to the client through /status
            state.update(state="failed", error=f"{type(error).__name__}: {error}")
        finally:
            state["finished_at"] = _now()

    @application.post("/crawl", status_code=202)
    async def start_crawl(request: CrawlRequest):
        try:
            crawl_config = CrawlConfig.from_env(
                max_depth=request.max_depth, max_pages=request.max_pages,
                delay_seconds=request.delay_seconds, include_patterns=request.include_patterns,
                exclude_patterns=request.exclude_patterns, same_host=request.same_host,
                respect_robots=request.respect_robots)
            options = RunOptions.from_env(analyzer_mode=request.analyzer_mode, push=request.push)
        except Exception as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        run_id = str(uuid4())
        runs[run_id] = {"run_id": run_id, "url": request.url, "state": "queued", "stage": None,
                        "started_at": _now(), "finished_at": None, "error": None,
                        "summary": {}, "timings": None}
        task = asyncio.create_task(execute(run_id, request, crawl_config, options))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return {"run_id": run_id, "status_url": f"/status/{run_id}",
                "results_url": f"/results/{run_id}"}

    @application.get("/status/{run_id}")
    async def status(run_id: str):
        if run_id not in runs:
            raise HTTPException(status_code=404, detail="unknown run id")
        return runs[run_id]

    @application.get("/runs")
    async def list_runs():
        return sorted(runs.values(), key=lambda r: r["started_at"], reverse=True)

    @application.get("/results/{run_id}")
    async def results(run_id: str):
        if run_id not in runs:
            raise HTTPException(status_code=404, detail="unknown run id")
        if run_id not in reports:
            raise HTTPException(status_code=409, detail=f"run is {runs[run_id]['state']}")
        return reports[run_id]

    return application


app = create_app()
