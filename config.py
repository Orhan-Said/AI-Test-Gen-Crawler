"""Settings for a run, read from environment variables or passed in directly.

Every value has a default, so the tool runs with no .env file at all.
"""
import os
import re
from dataclasses import dataclass, replace

DEFAULT_USER_AGENT = "AI-Test-Gen-Crawler/1.0 (+https://github.com/Orhan-Said/AI-Test-Gen-Crawler)"


def _env_bool(name, default):
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name, default):
    raw = os.getenv(name)
    return int(raw) if raw and raw.strip() else default


def _env_float(name, default):
    raw = os.getenv(name)
    return float(raw) if raw and raw.strip() else default


def _env_list(name):
    raw = os.getenv(name, "")
    return [part.strip() for part in raw.split(",") if part.strip()]


@dataclass(frozen=True)
class CrawlConfig:  # pylint: disable=too-many-instance-attributes
    """Limits and rules for one crawl.

    include_patterns and exclude_patterns are Python regular expressions,
    matched with re.search against the full URL. A URL is crawled when it
    matches at least one include pattern (or there are none) and no
    exclude pattern. The start URL is always crawled.
    """

    max_depth: int = 2
    max_pages: int = 20
    delay_seconds: float = 0.5
    include_patterns: tuple = ()
    exclude_patterns: tuple = ()
    same_host: bool = True
    respect_robots: bool = True
    headless: bool = True
    reuse_stored_pages: bool = False
    user_agent: str = DEFAULT_USER_AGENT
    page_timeout_ms: int = 30000

    def __post_init__(self):
        if self.max_depth < 0:
            raise ValueError("max_depth must be 0 or more")
        if self.max_pages < 1:
            raise ValueError("max_pages must be 1 or more")
        if self.delay_seconds < 0:
            raise ValueError("delay_seconds must be 0 or more")
        for pattern in (*self.include_patterns, *self.exclude_patterns):
            re.compile(pattern)

    @classmethod
    def from_env(cls, **overrides):
        """Build a config from CRAWL_* variables, then apply overrides that are not None."""
        base = cls(
            max_depth=_env_int("CRAWL_MAX_DEPTH", cls.max_depth),
            max_pages=_env_int("CRAWL_MAX_PAGES", cls.max_pages),
            delay_seconds=_env_float("CRAWL_DELAY_SECONDS", cls.delay_seconds),
            include_patterns=tuple(_env_list("CRAWL_INCLUDE")),
            exclude_patterns=tuple(_env_list("CRAWL_EXCLUDE")),
            same_host=_env_bool("CRAWL_SAME_HOST", cls.same_host),
            respect_robots=_env_bool("CRAWL_RESPECT_ROBOTS", cls.respect_robots),
            headless=_env_bool("CRAWL_HEADLESS", cls.headless),
            reuse_stored_pages=_env_bool("CRAWL_REUSE_STORED_PAGES", cls.reuse_stored_pages),
            user_agent=os.getenv("CRAWL_USER_AGENT") or DEFAULT_USER_AGENT,
        )
        clean = {k: (tuple(v) if isinstance(v, list) else v)
                 for k, v in overrides.items() if v is not None}
        return replace(base, **clean)


@dataclass(frozen=True)
class LLMConfig:
    """Connection details for an OpenAI-compatible chat completions API."""

    api_key: str
    model: str = "gpt-4o-mini"
    base_url: str | None = None
    timeout_seconds: float = 60.0

    @classmethod
    def from_env(cls):
        """Return a config, or None when OPENAI_API_KEY is not set."""
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if not key:
            return None
        return cls(
            api_key=key,
            model=os.getenv("OPENAI_MODEL", "").strip() or cls.model,
            base_url=os.getenv("OPENAI_BASE_URL", "").strip() or None,
            timeout_seconds=_env_float("OPENAI_TIMEOUT_SECONDS", cls.timeout_seconds),
        )


@dataclass(frozen=True)
class RunOptions:
    """What to do with the generated files."""

    output_dir: str = "outputs"
    analyzer_mode: str = "auto"   # auto, llm or rules
    compile_check: str = "on"     # on or skip
    push: bool = False
    repo_url: str | None = None

    def __post_init__(self):
        if self.analyzer_mode not in ("auto", "llm", "rules"):
            raise ValueError("analyzer_mode must be auto, llm or rules")
        if self.compile_check not in ("on", "skip"):
            raise ValueError("compile_check must be on or skip")

    @classmethod
    def from_env(cls, **overrides):
        base = cls(
            output_dir=os.getenv("OUTPUT_DIR", "").strip() or cls.output_dir,
            analyzer_mode=os.getenv("ANALYZER_MODE", "").strip() or cls.analyzer_mode,
            compile_check=os.getenv("COMPILE_CHECK", "").strip() or cls.compile_check,
            push=_env_bool("PUSH_TO_REPO", cls.push),
            repo_url=os.getenv("REPO_URL", "").strip() or None,
        )
        return replace(base, **{k: v for k, v in overrides.items() if v is not None})
