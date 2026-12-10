"""Free-tier LLM access: Groq and Gemini through their OpenAI-compatible REST endpoints.

complete(messages) tries every model in turn, PRIMARY's models first, then the other
provider's, within a 6 s budget (3.5 s per try, the last try gets what is left).
Each model has its own state:
  404 / model not found          -> removed for the rest of the process
  429 per minute, 413 too large  -> 60 s cooldown
  429 per day                    -> cooldown until the next UTC midnight
  5xx (503 "high demand")        -> 30 s cooldown
  timeout, invalid JSON, other   -> just move on to the next model
"""

import asyncio
import datetime as dt
import json
import logging
import time
from dataclasses import dataclass, field

import httpx

from app.compiler.settings import model_list, setting

log = logging.getLogger("compiler")

TRY_TIMEOUT_S = 3.5
TOTAL_BUDGET_S = 6.0
RATE_COOLDOWN_S = 60.0
BUSY_COOLDOWN_S = 30.0
MAX_IN_FLIGHT = 4  # per provider
OPTIONAL_PARAMS = ("reasoning_effort", "response_format", "temperature")

ENDPOINTS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY", "GROQ_MODELS"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "GEMINI_API_KEY", "GEMINI_MODELS"),
}


class LlmError(Exception):
    """A failed call. kind: timeout, rate, too_large, daily, not_found, busy, bad_json,
    network, auth, other, none_left."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail[:300]}")
        self.kind = kind


@dataclass
class Provider:
    name: str
    url: str
    key: str
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(MAX_IN_FLIGHT))
    dropped: set = field(default_factory=set)  # (model, param) pairs a model rejected


@dataclass
class Model:
    provider: Provider
    name: str
    removed: bool = False
    cooldown_until: float = 0.0  # time.time() seconds

    def ready(self) -> bool:
        return bool(self.provider.key) and not self.removed and time.time() >= self.cooldown_until

    def label(self) -> str:
        return f"{self.provider.name}/{self.name}"


_models: dict[str, list[Model]] = {}
_client: httpx.AsyncClient | None = None


def models_by_provider() -> dict[str, list[Model]]:
    """Every configured model of each provider, in its configured order (built once)."""
    if not _models:
        for name, (url, key_name, models_name) in ENDPOINTS.items():
            provider = Provider(name, url, setting(key_name))
            _models[name] = [Model(provider, model) for model in model_list(models_name)]
    return _models


def find_model(provider: str, model: str) -> Model:
    found = [m for m in models_by_provider().get(provider, []) if m.name == model]
    if found:
        return found[0]
    url, key_name, _ = ENDPOINTS[provider]
    return Model(Provider(provider, url, setting(key_name)), model)


def candidates() -> list[Model]:
    """Ready models, PRIMARY's first."""
    primary = setting("PRIMARY").strip().lower()
    groups = models_by_provider()
    order = sorted(groups, key=lambda name: name != primary)
    return [m for name in order for m in groups[name] if m.ready()]


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient()
    return _client


async def aclose() -> None:
    if _client is not None:
        await _client.aclose()


# ---------------------------------------------------------------- one request

def reasoning_effort(model: str) -> str | None:
    """Gemini Flash and gpt-oss think by default: ask for little. Others get none."""
    return "low" if model.startswith("gemini") or "gpt-oss" in model else None


def request_body(model: Model, messages: list[dict]) -> dict:
    body = {"model": model.name, "messages": messages, "temperature": 0,
            "response_format": {"type": "json_object"},
            "reasoning_effort": reasoning_effort(model.name)}
    return {k: v for k, v in body.items()
            if v is not None and (model.name, k) not in model.provider.dropped}


async def _post(provider: Provider, body: dict, timeout: float) -> httpx.Response:
    headers = {"Authorization": f"Bearer {provider.key}"}
    return await _http().post(provider.url, json=body, headers=headers, timeout=timeout)


def is_daily_quota(text: str) -> bool:
    """A 429 about a per-day quota: Gemini "requests per day" / quotaId "...PerDay...",
    Groq "requests per day (RPD)" / "tokens per day (TPD)"."""
    lowered = text.lower()
    return "per day" in lowered or "perday" in lowered


def error_kind(status: int, text: str) -> str:
    lowered = text.lower()
    if status == 429:
        return "daily" if is_daily_quota(lowered) else "rate"
    if status == 413:
        return "too_large"
    if status == 404 or ("model" in lowered and ("not found" in lowered or "does not exist" in lowered
                                                 or "decommissioned" in lowered)):
        return "not_found"
    if status >= 500:
        return "busy"
    return "auth" if status in (401, 403) else "other"


def _rejected_param(response: httpx.Response, body: dict) -> str | None:
    """The optional parameter a 400 complains about, if any."""
    if response.status_code != 400:
        return None
    text = response.text.lower()
    return next((p for p in OPTIONAL_PARAMS if p in body and p in text), None)


def balance_brackets(text: str) -> str:
    """The text with closers that match no open bracket dropped and the brackets
    still open closed: repairs a reply with one } too many or cut before its end."""
    out, stack, in_string, escaped = [], [], False, False
    for char in text:
        if in_string:
            escaped = char == "\\" and not escaped
            in_string = not (char == '"' and not escaped)
        elif char == '"':
            in_string = True
        elif char in "[{":
            stack.append("]" if char == "[" else "}")
        elif char in "]}":
            if not stack or stack[-1] != char:
                continue  # a closer with nothing to close: dropped
            stack.pop()
        out.append(char)
    return "".join(out) + "".join(reversed(stack))


def parse_json(text: str) -> dict:
    """The reply as a JSON object; else the text between the first { and the last };
    else that text with its brackets balanced (the rule validator checks the result)."""
    start = text.find("{")
    for candidate in (text, text[start: text.rfind("}") + 1], balance_brackets(text[start:])):
        try:
            value = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(value, dict):
            return value
    raise LlmError("bad_json", text)


def _failed_generation(response: httpx.Response) -> str:
    """Groq's JSON mode refused the model's text but returns it: we try to parse it."""
    try:
        return response.json()["error"]["failed_generation"] or ""
    except (ValueError, KeyError, TypeError):
        return ""


def _reply_text(response: httpx.Response) -> str:
    try:
        return response.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise LlmError("bad_json", f"unexpected reply shape: {error}") from error


async def call_model(model: Model, messages: list[dict], timeout: float) -> dict:
    """One answer from one model, as a JSON object. A rejected optional parameter is
    dropped for this model and the call repeated. Raises LlmError."""
    provider = model.provider
    for _ in range(len(OPTIONAL_PARAMS) + 1):
        body = request_body(model, messages)
        try:
            response = await _post(provider, body, timeout)
        except httpx.TimeoutException as error:
            raise LlmError("timeout", f"{model.label()} after {timeout:.1f}s") from error
        except httpx.HTTPError as error:
            raise LlmError("network", repr(error)) from error
        param = _rejected_param(response, body)
        if param:
            log.warning("compiler: %s rejected %s; dropping it", model.label(), param)
            provider.dropped.add((model.name, param))
            continue
        if response.status_code == 400 and "json_validate_failed" in response.text:
            return parse_json(_failed_generation(response))
        if response.status_code != 200:
            raise LlmError(error_kind(response.status_code, response.text),
                           f"{model.label()} HTTP {response.status_code} {response.text}")
        return parse_json(_reply_text(response))
    raise LlmError("other", "every optional parameter was rejected")


# ---------------------------------------------------------------- rotation

def next_utc_midnight() -> float:
    tomorrow = dt.datetime.now(dt.UTC).date() + dt.timedelta(days=1)
    return dt.datetime.combine(tomorrow, dt.time(), dt.UTC).timestamp()


def penalize(model: Model, kind: str) -> None:
    """Take a failed model out of rotation for as long as its error says."""
    if kind == "not_found":
        model.removed = True
        log.warning("compiler: %s not found; removed", model.label())
    elif kind == "daily":
        model.cooldown_until = next_utc_midnight()
        log.warning("compiler: %s daily quota used up; resting until UTC midnight", model.label())
    elif kind in ("rate", "too_large"):
        model.cooldown_until = time.time() + RATE_COOLDOWN_S
    elif kind == "busy":
        model.cooldown_until = time.time() + BUSY_COOLDOWN_S


async def ask_model(model: Model, messages: list[dict], timeout: float) -> dict:
    """call_model within timeout, holding a slot of the provider's semaphore."""
    try:
        async with asyncio.timeout(timeout), model.provider.semaphore:
            return await call_model(model, messages, timeout)
    except TimeoutError as error:
        raise LlmError("timeout", f"{model.label()} after {timeout:.1f}s") from error


async def complete(messages: list[dict]) -> dict:
    """The JSON answer of the first model that gives one within the 6 s budget."""
    deadline = time.monotonic() + TOTAL_BUDGET_S
    order = candidates()
    errors = []
    for index, model in enumerate(order):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        is_last = index == len(order) - 1
        try:
            return await ask_model(model, messages, remaining if is_last else min(TRY_TIMEOUT_S, remaining))
        except LlmError as error:
            penalize(model, error.kind)
            errors.append(f"{model.label()} {error.kind}")
    raise LlmError("none_left", ", ".join(errors) or "no model is ready")
