"""Rule texts → compiled rules {when, then {decision, reason, freeze}, stop}.

All texts go to the model in as few requests as fit the token limit. For each answer
the outcome words are read deterministically (they win) and the rule is validated.
A rule missing or invalid in the reply is asked again alone, once; then it fails.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from app.compiler import llm
from app.compiler.keywords import closest_keywords
from app.compiler.outcome import apply_outcome
from app.compiler.prompt import batch_messages, retry_messages, split_batches
from app.compiler.validator import normalize, unlisted_facts, validate

log = logging.getLogger("compiler")

Ask = Callable[[list[dict]], Awaitable[dict]]


def finish(text: str, answer) -> tuple[dict | None, str | None]:
    """The answer shaped as a compiled rule with the outcome words applied, and why it
    is invalid (None when it is valid)."""
    if not isinstance(answer, dict):
        return None, "the rule is missing from the reply"
    rule = apply_outcome(text, normalize(answer))
    return rule, validate(rule)


def first_try_error(rule: dict | None, error: str | None) -> str | None:
    """On the first try, a fact that is no keyword of the table (and not "unknown.")
    is also sent back once. On the second try it is kept: it reads as missing."""
    unlisted = [] if error else unlisted_facts(rule)
    if not unlisted:
        return error
    hints = "; ".join(f"{fact} is not a keyword (closest listed: "
                      f"{', '.join(closest_keywords(fact)) or 'none'})" for fact in unlisted)
    return (f"{hints}. Use the listed keyword whose meaning fits exactly, "
            'or "unknown.<name>" if none does')


def answers_by_index(reply: dict, count: int) -> dict[int, dict]:
    """The reply's entries by their "i" (or position). A lone rule answering a batch
    of one is accepted too."""
    items = reply.get("rules")
    if not isinstance(items, list):
        return {0: reply} if count == 1 and "when" in reply else {}
    if count == 1 and len(items) == 1:
        return {0: items[0]}
    found = {}
    for position, item in enumerate(items):
        index = item.get("i", position) if isinstance(item, dict) else None
        if type(index) is int and 0 <= index < count and index not in found:
            found[index] = item
    return found


async def _ask_alone(text: str, answer, error: str, ask: Ask) -> dict | None:
    """The second and last try for one text."""
    try:
        reply = await ask(retry_messages(text, answer, error))
    except llm.LlmError as failure:
        log.warning("compiler: retry failed (%s): %.80s", failure, text)
        return None
    rule, error = finish(text, answers_by_index(reply, 1).get(0))
    if error:
        log.warning("compiler: rule invalid twice (%s): %.80s", error, text)
    return None if error else rule


async def compile_batch(texts: list[str], ask: Ask) -> dict[str, dict]:
    """Compiled rules of one batch, by text; texts that failed are left out."""
    try:
        reply = await ask(batch_messages(texts))
    except llm.LlmError as failure:
        log.warning("compiler: no model answered (%s)", failure)
        return {}
    answers = answers_by_index(reply, len(texts))
    results = [(rule, first_try_error(rule, error))
               for rule, error in (finish(text, answers.get(i)) for i, text in enumerate(texts))]
    compiled = {text: rule for text, (rule, error) in zip(texts, results) if error is None}
    retry = [(i, text, error) for i, (text, (_, error)) in enumerate(zip(texts, results)) if error]
    second = await asyncio.gather(*(_ask_alone(text, answers.get(i), error, ask)
                                    for i, text, error in retry))
    return {**compiled, **{text: rule for (_, text, _), rule in zip(retry, second) if rule}}


async def compile_texts(texts: list[str], ask: Ask | None = None) -> dict[str, dict]:
    """Compile the texts, batches in parallel. ask sends messages to a model and returns
    its JSON (default: llm.complete, with model rotation and failover)."""
    ask = ask or llm.complete
    batches = await asyncio.gather(*(compile_batch(b, ask) for b in split_batches(texts)))
    return {text: rule for batch in batches for text, rule in batch.items()}
