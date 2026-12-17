"""Provider-agnostic LLM boundary.

One small interface — ``complete(system, prompt) -> LLMResponse`` — and one
real adapter (``OpenAICompatibleProvider``). Any endpoint that implements the
OpenAI chat-completions shape works by changing config only: OpenAI, Azure
OpenAI-compatible gateways, OpenRouter, Together, Groq, Ollama, vLLM, LM Studio.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .config import LLMConfig


class LLMError(RuntimeError):
    """A model call failed in a way the caller can report."""


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str = ""


@dataclass
class Usage:
    """Token and call accounting shared by synthesis and verification."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, response: LLMResponse) -> None:
        self.calls += 1
        self.input_tokens += max(0, int(response.input_tokens))
        self.output_tokens += max(0, int(response.output_tokens))

    def cost(self, price_input_per_mtok: float, price_output_per_mtok: float) -> float:
        return (
            self.input_tokens / 1_000_000 * price_input_per_mtok
            + self.output_tokens / 1_000_000 * price_output_per_mtok
        )


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def complete(self, system: str, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        ...


class OpenAICompatibleProvider:
    """Adapter for ``POST {base_url}/chat/completions``."""

    name = "openai-compatible"

    def __init__(self, config: LLMConfig, api_key: str | None = None):
        self.config = config
        self.base_url = config.base_url.rstrip("/")
        self.model = config.model
        self._api_key = api_key if api_key is not None else os.environ.get(config.api_key_env, "")
        if not self._api_key:
            raise LLMError(
                f"Environment variable {config.api_key_env} is not set. "
                "Export an API key for your endpoint, or run with --provider offline."
            )
        if not self.base_url:
            raise LLMError("llm.base_url is empty.")
        self.name = f"openai-compatible:{self.model}"

    def complete(self, system: str, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": self.config.temperature,
            "max_tokens": max_output_tokens or self.config.max_output_tokens,
        }
        payload = json.dumps(body).encode("utf-8")
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "codebase-explainer/0.1",
        }
        last_error = ""
        for attempt in range(2):
            request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                    raw = response.read().decode("utf-8", errors="replace")
                break
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:400]
                except OSError:
                    pass
                last_error = _sanitize(f"HTTP {exc.code}: {detail or exc.reason}", self._api_key)
                if exc.code in {429, 500, 502, 503, 504} and attempt == 0:
                    time.sleep(1.0)
                    continue
                raise LLMError(f"Model endpoint {self.base_url} failed: {last_error}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                last_error = _sanitize(f"connection failed: {reason}", self._api_key)
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                raise LLMError(f"Could not reach model endpoint {self.base_url}: {last_error}") from exc
        else:  # pragma: no cover - loop always breaks or raises
            raise LLMError(f"Model endpoint failed: {last_error}")

        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
            if not isinstance(content, str):
                raise ValueError("message content is not text")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError(
                f"Endpoint {self.base_url} returned an unexpected chat-completion response."
            ) from exc
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or estimate_tokens(system + prompt))
        output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or estimate_tokens(content))
        return LLMResponse(text=content, input_tokens=input_tokens, output_tokens=output_tokens, model=self.model)


def _sanitize(text: str, secret: str) -> str:
    if secret:
        text = text.replace(secret, "[redacted]")
    return text


def estimate_tokens(text: str) -> int:
    """Cheap, deliberately conservative token estimate for budgeting."""
    return max(1, (len(text) + 3) // 4)


def build_provider(config: LLMConfig) -> LLMProvider | None:
    """Return a provider, or None for openly-labelled offline mode."""
    provider = config.provider.lower()
    if provider == "offline":
        return None
    if provider in {"openai-compatible", "openai"}:
        api_key = os.environ.get(config.api_key_env)
        return OpenAICompatibleProvider(config, api_key=api_key)
    raise LLMError(f"Unknown provider: {config.provider!r}")
