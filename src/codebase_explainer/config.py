"""Configuration loading: defaults, TOML file and CLI overrides."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Raised when a configuration file or option is invalid."""


@dataclass
class LLMConfig:
    # "offline" needs no key. "openai-compatible" talks to any endpoint that
    # implements POST {base_url}/chat/completions.
    provider: str = "offline"
    model: str = "gpt-4.1-mini"
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    temperature: float = 0.1
    timeout_seconds: float = 120.0
    max_output_tokens: int = 1800
    price_input_per_mtok: float = 0.0
    price_output_per_mtok: float = 0.0


@dataclass
class Limits:
    max_file_bytes: int = 200_000
    max_files: int = 3_000
    max_llm_files: int = 180
    max_context_chars: int = 9_000
    token_budget: int = 700_000
    max_usd: float | None = None
    confirm_over_usd: float = 0.0
    clone_depth: int = 50
    max_modules: int = 36
    keep_full_text_files: int = 3  # start-here files get a larger prompt slice


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    limits: Limits = field(default_factory=Limits)
    output: str = "codebase-report.html"
    cache_dir: str = ".codebase-explainer/cache.sqlite3"


def _check_keys(table: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigError(f"Unknown option(s) in {where}: {', '.join(unknown)}")


def _apply(table: dict[str, Any], target: Any, where: str) -> None:
    valid = {f.name for f in fields(target)}
    _check_keys({k: v for k, v in table.items() if k != "prompt_version"}, valid, where)
    for key, value in table.items():
        if key == "prompt_version":
            continue
        current = getattr(target, key)
        if isinstance(current, bool):
            if not isinstance(value, bool):
                raise ConfigError(f"{where}.{key} must be true or false")
        elif isinstance(current, float):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ConfigError(f"{where}.{key} must be a number")
            value = float(value)
        elif isinstance(current, int) and current is not None:
            if not isinstance(value, int) or isinstance(value, bool):
                raise ConfigError(f"{where}.{key} must be an integer")
        if key == "max_usd" and value is not None:
            if not isinstance(value, (int, float)) or value < 0:
                raise ConfigError(f"{where}.max_usd must be a positive number or omitted")
            value = float(value)
        setattr(target, key, value)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load configuration from a TOML file, or defaults if none is given.

    When *path* is omitted, ``.codebase-explainer.toml`` in the current
    directory is used if it exists. Environment variables provide one more
    layer for secrets-free settings only (never API keys themselves).
    """
    config = Config()
    chosen: Path | None = Path(path) if path else None
    if chosen is None:
        candidate = Path(".codebase-explainer.toml")
        if candidate.exists():
            chosen = candidate
    if chosen is not None:
        if not chosen.exists():
            raise ConfigError(f"Config file not found: {chosen}")
        try:
            data = tomllib.loads(chosen.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise ConfigError(f"Could not parse {chosen}: {exc}") from exc
        _check_keys(data, {"llm", "limits", "output", "cache_dir"}, str(chosen))
        if "llm" in data:
            _apply(data["llm"], config.llm, "llm")
        if "limits" in data:
            _apply(data["limits"], config.limits, "limits")
        if "output" in data:
            if not isinstance(data["output"], str):
                raise ConfigError("output must be a string")
            config.output = data["output"]
        if "cache_dir" in data:
            if not isinstance(data["cache_dir"], str):
                raise ConfigError("cache_dir must be a string")
            config.cache_dir = data["cache_dir"]

    env = os.environ
    if env.get("CODEBASE_EXPLAINER_PROVIDER"):
        config.llm.provider = env["CODEBASE_EXPLAINER_PROVIDER"]
    if env.get("CODEBASE_EXPLAINER_MODEL"):
        config.llm.model = env["CODEBASE_EXPLAINER_MODEL"]
    if env.get("CODEBASE_EXPLAINER_BASE_URL"):
        config.llm.base_url = env["CODEBASE_EXPLAINER_BASE_URL"]
    validate_config(config)
    return config


def validate_config(config: Config) -> None:
    provider = config.llm.provider.lower()
    if provider not in {"offline", "openai-compatible", "openai"}:
        raise ConfigError(
            f"Unknown provider {config.llm.provider!r}. Use 'offline' or 'openai-compatible'."
        )
    if config.llm.temperature < 0 or config.llm.temperature > 2:
        raise ConfigError("llm.temperature must be between 0 and 2")
    if config.limits.max_file_bytes < 256:
        raise ConfigError("limits.max_file_bytes must be at least 256")
    if config.limits.max_files < 1 or config.limits.max_llm_files < 1:
        raise ConfigError("limits.max_files and limits.max_llm_files must be positive")
    if config.limits.token_budget < 1_000:
        raise ConfigError("limits.token_budget must be at least 1000")
    if config.llm.price_input_per_mtok < 0 or config.llm.price_output_per_mtok < 0:
        raise ConfigError("Token prices cannot be negative")
