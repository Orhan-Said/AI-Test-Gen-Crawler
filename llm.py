"""Thin client for an OpenAI-compatible chat completions API that returns JSON.

OPENAI_BASE_URL lets any compatible server stand in, including the local
fake in devtools/fake_services.py.
"""
import json
import threading
from dataclasses import dataclass

from openai import OpenAI

from config import LLMConfig


class LLMError(RuntimeError):
    """The model call failed or its reply was not a JSON object."""


@dataclass
class Usage:
    calls: int = 0
    prompt_chars: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def as_dict(self):
        return dict(self.__dict__)


class LLMClient:
    def __init__(self, config: LLMConfig, client=None):
        self.config = config
        self._client = client or OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.timeout_seconds,
            max_retries=1,
        )
        self.usage = Usage()
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls):
        """Return a client, or None when no API key is configured."""
        config = LLMConfig.from_env()
        return cls(config) if config else None

    def complete_json(self, system, user):
        """Send one system and one user message and return the parsed JSON object."""
        try:
            response = self._client.chat.completions.create(
                model=self.config.model,
                temperature=0,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
            )
        except Exception as error:
            raise LLMError(f"model call failed: {error}") from error

        with self._lock:
            self.usage.calls += 1
            self.usage.prompt_chars += len(system) + len(user)
            if response.usage:
                self.usage.prompt_tokens += response.usage.prompt_tokens or 0
                self.usage.completion_tokens += response.usage.completion_tokens or 0

        content = response.choices[0].message.content or ""
        try:
            data = json.loads(content)
        except json.JSONDecodeError as error:
            raise LLMError(f"model reply is not JSON: {error}") from error
        if not isinstance(data, dict):
            raise LLMError("model reply is JSON but not an object")
        return data
