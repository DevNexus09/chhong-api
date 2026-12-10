"""Compiler settings: the process environment first, then a .env file in the repo root.

A tiny loader of our own (no python-dotenv). Values are never printed.
"""

import os
from functools import cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULTS = {
    "PRIMARY": "groq",
    "GROQ_MODELS": "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b",
    "GEMINI_MODELS": "gemini-3-flash-preview,gemini-3.5-flash,gemini-3.6-flash,"
                     "gemini-3.7-flash,gemini-3.8-flash",
    "DATA_DIR": "./data",
}


@cache
def _dotenv() -> dict[str, str]:
    """KEY=VALUE lines of REPO_ROOT/.env; blank lines and # comments skipped."""
    path = REPO_ROOT / ".env"
    if not path.is_file():
        return {}
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        values[key] = value.strip().strip('"').strip("'")
    return values


def setting(name: str) -> str:
    """The value of a setting: environment, then .env, then the default, else ""."""
    value = os.environ.get(name)
    if value:
        return value
    return _dotenv().get(name) or DEFAULTS.get(name, "")


def model_list(name: str) -> list[str]:
    """A comma-separated model setting as a clean list."""
    return [model.strip() for model in setting(name).split(",") if model.strip()]
