"""Self-test of the rule compiler. Calls the real free-tier models, cache bypassed.

    uv run python -m app.compiler.selftest              # (a) seed; Groq models on all cases
    uv run python -m app.compiler.selftest --gemini     # Gemini models, Night 0 texts only
    uv run python -m app.compiler.selftest --failover   # simulated 429s on the primary
    options: --models groq:openai/gpt-oss-20b,...   --cases N0-1,C07   --skip-seed

Cases are tests/compiler_cases.json ("night0" and "cases"), sent in batches exactly as
at runtime, one batch at a time, 2 s apart; per-minute limits are waited out. The table
shows correct / total, the latency of each successful request (p50, p95) and the
largest request in tokens.
"""

import argparse
import asyncio
import json
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field

import httpx

from app.compiler import NEVER, compile_ruleset_async, get_compiled, llm
from app.compiler.compile import compile_batch, compile_texts
from app.compiler.prompt import split_batches
from app.compiler.settings import DEFAULTS, REPO_ROOT

CASES_PATH = REPO_ROOT / "tests" / "compiler_cases.json"
GROQ_MODELS = "groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b"
GEMINI_MODELS = "gemini:gemini-3.5-flash,gemini:gemini-3-flash-preview"
PAUSE_S = 2.0
CALL_TIMEOUT_S = 30.0
MAX_RATE_WAITS = 4
UNAVAILABLE_KINDS = {"daily", "not_found", "auth"}


@dataclass
class ModelResult:
    label: str
    correct: int = 0
    total: int = 0
    latencies: list = field(default_factory=list)
    tokens: list = field(default_factory=list)
    unavailable: str = ""
    wrong: list = field(default_factory=list)


def load_cases(only: set[str], night0_only: bool = False) -> list[dict]:
    data = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = data["night0"] + ([] if night0_only else data["cases"])
    return [c for c in cases if not only or c["id"] in only]


def _comparable(value):
    """Any fact starting with "unknown." stands for every undefined keyword."""
    if isinstance(value, dict):
        fact = value.get("fact")
        if isinstance(fact, str) and fact.startswith("unknown."):
            value = {**value, "fact": "unknown.*"}
        return {k: _comparable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_comparable(v) for v in value]
    return value


def same_rule(expected: dict, got) -> bool:
    # json.dumps keeps true distinct from 1 (Python's True == 1 would not).
    def dump(rule):
        return json.dumps(_comparable(rule), sort_keys=True, ensure_ascii=False)
    return dump(expected) == dump(got)


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)] if ordered else float("nan")


# ---------------------------------------------------------------- recording

_usage: list[int] = []  # total_tokens of every successful reply


def record_usage() -> None:
    """Wrap llm._post so every reply's token usage is recorded."""
    real_post = llm._post

    async def post(provider, body, timeout):
        response = await real_post(provider, body, timeout)
        if response.status_code == 200:
            try:
                _usage.append(response.json()["usage"]["total_tokens"])
            except (ValueError, KeyError, TypeError):
                pass
        return response
    llm._post = post


def wait_seconds(message: str) -> float:
    """The wait a per-minute 429 asks for ("try again in 1m2.5s"), else 60 s."""
    match = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", message)
    return int(match.group(1) or 0) * 60 + float(match.group(2)) + 1 if match else 60.0


# ---------------------------------------------------------------- (a) seed

async def check_seed() -> None:
    async def no_model(messages):
        raise AssertionError("the seed cache should answer without a model")
    night0 = load_cases(set(), night0_only=True)
    ruleset = {"version": "N0", "default": {"decision": "APPROVE", "reason": "NONE"},
               "rules": [{"id": c["id"], "priority": 1, "enabled": True, "text": c["text"]}
                         for c in night0]}
    real_complete, llm.complete = llm.complete, no_model
    try:
        compiled = compile_ruleset_async(ruleset)
        got = [await get_compiled(rule, 0) for rule in compiled.rules]
    finally:
        llm.complete = real_complete
    ok = [g is not NEVER and same_rule(c["expected"], g) for c, g in zip(night0, got)]
    print(f"(a) seed cache: {sum(ok)}/{len(ok)} Night 0 texts answered at once, no model call")


# ---------------------------------------------------------------- models

def fixed_ask(model: llm.Model, result: ModelResult):
    """An ask() bound to one model; waits out per-minute limits; records latency."""
    async def ask(messages: list[dict]) -> dict:
        for _ in range(MAX_RATE_WAITS):
            started = time.perf_counter()
            try:
                answer = await llm.ask_model(model, messages, CALL_TIMEOUT_S)
            except llm.LlmError as error:
                if error.kind not in ("rate", "too_large"):
                    raise
                wait = wait_seconds(str(error))
                print(f"   {model.label()}: {error.kind}, waiting {wait:.0f}s")
                await asyncio.sleep(wait)
                continue
            result.latencies.append(time.perf_counter() - started)
            result.tokens.append(_usage[-1] if _usage else 0)
            return answer
        raise llm.LlmError("rate", "still limited after waiting")
    return ask


def score(result: ModelResult, batch: list[dict], compiled: dict[str, dict]) -> None:
    for case in batch:
        got = compiled.get(case["text"], {"error": "not compiled"})
        result.total += 1
        if same_rule(case["expected"], got):
            result.correct += 1
        else:
            result.wrong.append((case["id"], case["expected"], got))


async def run_model(provider: str, name: str, cases: list[dict]) -> ModelResult:
    model = llm.find_model(provider, name)
    result = ModelResult(model.label())
    if not model.provider.key:
        result.unavailable = "no API key"
        return result
    by_text = {c["text"]: c for c in cases}
    unavailable = []

    async def ask(messages):  # stops the run on a quota / missing-model error
        try:
            return await fixed_ask(model, result)(messages)
        except llm.LlmError as error:
            if error.kind in UNAVAILABLE_KINDS:
                unavailable.append(str(error)[:200])
            raise
    for index, texts in enumerate(split_batches(list(by_text))):
        if index:
            await asyncio.sleep(PAUSE_S)
        compiled = await compile_batch(texts, ask)
        if unavailable:
            result.unavailable = unavailable[0]
            break
        score(result, [by_text[t] for t in texts], compiled)
    return result


async def run_provider(models: list[tuple[str, str]], cases) -> list[ModelResult]:
    return [await run_model(provider, name, cases) for provider, name in models]


def print_wrong(results: list[ModelResult]) -> None:
    for r in results:
        for case_id, expected, got in r.wrong:
            print(f"\n  WRONG {r.label} {case_id}"
                  f"\n    expected {json.dumps(expected, ensure_ascii=False)}"
                  f"\n    got      {json.dumps(got, ensure_ascii=False)}")


def print_table(results: list[ModelResult]) -> None:
    print("\nprovider | model | correct / total | requests | p50 | p95 | max tokens/request")
    for r in results:
        provider, _, model = r.label.partition("/")
        if r.unavailable and not r.total:
            print(f"{provider} | {model} | unavailable ({r.unavailable[:120]})")
            continue
        note = f"  [then unavailable: {r.unavailable[:120]}]" if r.unavailable else ""
        print(f"{provider} | {model} | {r.correct} / {r.total} | {len(r.latencies)} | "
              f"{percentile(r.latencies, .5):.2f}s | {percentile(r.latencies, .95):.2f}s | "
              f"{max(r.tokens, default=0)}{note}")


async def check_models(cases: list[dict], spec: str) -> None:
    by_provider: dict[str, list[tuple[str, str]]] = {}
    for item in spec.split(","):
        provider, _, name = item.partition(":")
        by_provider.setdefault(provider, []).append((provider, name))
    groups = await asyncio.gather(*(run_provider(m, cases) for m in by_provider.values()))
    results = [r for group in groups for r in group]
    print_wrong(results)
    print_table(results)


# ---------------------------------------------------------------- failover

async def check_failover(cases: list[dict]) -> None:
    """The recommended settings, a 429 on every model of the primary: the backup answers."""
    for name in ("PRIMARY", "GROQ_MODELS", "GEMINI_MODELS"):
        os.environ[name] = DEFAULTS[name]
    primary, real_post, trace = DEFAULTS["PRIMARY"], llm._post, []

    async def post(provider, body, timeout):
        started = time.perf_counter()
        if provider.name == primary:
            response = httpx.Response(429, text='{"error": "simulated per-minute rate limit"}')
        else:
            response = await real_post(provider, body, timeout)
        trace.append(f"{provider.name}/{body['model']} -> HTTP {response.status_code} "
                     f"({time.perf_counter() - started:.2f}s)")
        return response
    llm._post = post
    try:
        case = cases[0]
        started = time.perf_counter()
        compiled = await compile_texts([case["text"]])
        verdict = "correct" if same_rule(case["expected"], compiled.get(case["text"])) else "WRONG"
        print(f"failover {case['id']} in {time.perf_counter() - started:.2f}s => {verdict}")
        print("  " + "\n  ".join(trace))
    finally:
        llm._post = real_post


# ---------------------------------------------------------------- main

async def main(args: argparse.Namespace) -> None:
    only = set(filter(None, args.cases.split(",")))
    record_usage()
    try:
        if args.failover:
            await check_failover(load_cases(only, night0_only=True))
            return
        if not args.skip_seed:
            await check_seed()
        cases = load_cases(only, night0_only=args.gemini)
        await check_models(cases, args.models or (GEMINI_MODELS if args.gemini else GROQ_MODELS))
    finally:
        await llm.aclose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gemini", action="store_true")
    parser.add_argument("--failover", action="store_true")
    parser.add_argument("--models", default="")
    parser.add_argument("--cases", default="")
    parser.add_argument("--skip-seed", action="store_true")
    asyncio.run(main(parser.parse_args()))
