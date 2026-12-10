"""Rule compiler (G5): English rule texts → compiled rules (Rule Language §1).

    compiled = compile_ruleset_async(ruleset)        # starts compiling now
    rule = await get_compiled(compiled.rules[0], 2.0)

For every rule text the order is: cache → app.rule_parser.parse() (a deterministic
parser; a rule it returns is validated, cached, and costs no API call) → the model.
The enabled rules left over are compiled together, in one request to the model (or a
few, if the ruleset is large). Each rule's "task" is an asyncio future
of its own: a cached text is resolved at once, and identical texts share one future.
A compile that fails is not cached; the next get_compiled for that text starts it again
(at most once per 10 s per text). Until a rule is compiled it is NEVER: it never matches
(Decision D3).
"""

import asyncio
import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.compiler.cache import rule_cache
from app.compiler.compile import compile_texts
from app.compiler.validator import validate
from app.rule_parser import parse

log = logging.getLogger("compiler")

RETRY_EVERY_S = 10.0

# A rule that never matches: an empty any is false. Shared and read-only: compare with `is`.
NEVER = {"when": {"any": []},
         "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
         "stop": False}


@dataclass(frozen=True)
class CompiledRuleset:
    version: Any
    default: Any  # {decision, reason}
    rules: list[dict]  # {id, priority, enabled, text, task}


SOURCES: Counter = Counter()  # where each lookup was answered: cache / parser / llm
_in_flight: dict[str, asyncio.Future] = {}
_last_start: dict[str, float] = {}
_running: set[asyncio.Task] = set()  # keeps batch tasks alive until they finish


def _resolved(value: dict) -> asyncio.Future:
    future = asyncio.get_running_loop().create_future()
    future.set_result(value)
    return future


def _future_for(text: Any, enabled: bool, to_compile: list[str]) -> asyncio.Future:
    """The cached rule, the compile in flight, or a new future whose text is added to
    to_compile. NEVER for a disabled rule that is not cached, a text tried less than
    10 s ago, or a text that is not a string."""
    if not isinstance(text, str):
        return _resolved(NEVER)
    cached = rule_cache().get(text)
    if cached is not None:
        SOURCES["cache"] += 1
        return _resolved(cached)
    parsed = parse_safely(text)
    if parsed is not None:
        SOURCES["parser"] += 1
        rule_cache().put_many({text: parsed})
        return _resolved(parsed)
    if not enabled:  # skipped completely: no model call
        return _resolved(NEVER)
    if text in _in_flight:
        return _in_flight[text]
    if time.monotonic() - _last_start.get(text, -RETRY_EVERY_S) < RETRY_EVERY_S:
        return _resolved(NEVER)
    SOURCES["llm"] += 1
    _last_start[text] = time.monotonic()
    _in_flight[text] = asyncio.get_running_loop().create_future()
    to_compile.append(text)
    return _in_flight[text]


def parse_safely(text: str) -> dict | None:
    """The deterministic parser's rule if it is sure and the validator agrees, else None."""
    try:
        rule = parse(text)
    except Exception:  # a parser bug must never cost the rule: the model still gets it
        log.exception("compiler: parser crashed on: %.80s", text)
        return None
    if rule is not None and validate(rule) is not None:
        log.warning("compiler: parser output rejected (%s): %.80s", validate(rule), text)
        return None
    return rule


async def _compile_and_resolve(texts: list[str]) -> None:
    try:
        compiled = await compile_texts(texts)
    except Exception as error:  # never leave a future unresolved
        log.exception("compiler: batch failed: %s", error)
        compiled = {}
    rule_cache().put_many(compiled)
    for text in texts:
        future = _in_flight.pop(text)
        if not future.done():
            future.set_result(compiled.get(text, NEVER))


def _start(texts: list[str]) -> None:
    if texts:
        task = asyncio.create_task(_compile_and_resolve(texts))
        _running.add(task)
        task.add_done_callback(_running.discard)


def compile_ruleset_async(ruleset: dict) -> CompiledRuleset:
    """Start compiling every enabled rule now. Must be called inside the event loop."""
    rules = ruleset.get("rules") if isinstance(ruleset.get("rules"), list) else []
    to_compile: list[str] = []
    entries = [{"id": rule.get("id"), "priority": rule.get("priority"),
                "enabled": rule.get("enabled"), "text": rule.get("text"),
                "task": _future_for(rule.get("text"), rule.get("enabled") is True, to_compile)}
               for rule in rules if isinstance(rule, dict)]
    _start(to_compile)
    return CompiledRuleset(ruleset.get("version"), ruleset.get("default"), entries)


async def get_compiled(rule: dict, timeout_s: float) -> dict:
    """The rule's compiled form {when, then, stop}, or NEVER if it is not ready within
    timeout_s or failed. A failed rule is compiled again (at most once per 10 s)."""
    task = rule["task"]
    if task.done() and task.result() is NEVER and rule.get("enabled") is True:
        to_compile: list[str] = []
        task = _future_for(rule.get("text"), True, to_compile)
        _start(to_compile)
    try:
        return await asyncio.wait_for(asyncio.shield(task), max(timeout_s, 0))
    except TimeoutError:
        return NEVER
