"""The messages sent to the model: the condensed rule language (with one worked
example) as the system prompt, then the numbered rule texts of one batch."""

import json
from functools import cache
from pathlib import Path

RULE_LANGUAGE_PATH = Path(__file__).with_name("rule_language.md")

# Token estimates used to keep one request under the free Groq limit (8000 per minute).
REQUEST_TOKEN_LIMIT = 7000
CHARS_PER_TOKEN = 3  # conservative: English runs nearer 4
ANSWER_TOKENS_PER_RULE = 250
REASONING_TOKENS = 1200


@cache
def system_prompt() -> str:
    return RULE_LANGUAGE_PATH.read_text(encoding="utf-8")


def estimate_tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN + 1


def rule_cost(text: str) -> int:
    """Estimated tokens one rule adds to a request: its text and its answer."""
    return estimate_tokens(text) + ANSWER_TOKENS_PER_RULE


def batch_capacity() -> int:
    """Tokens left for rules in one request, after the system prompt and reasoning."""
    return REQUEST_TOKEN_LIMIT - estimate_tokens(system_prompt()) - REASONING_TOKENS


def split_batches(texts: list[str]) -> list[list[str]]:
    """Consecutive groups of texts whose estimated request size fits the limit.
    A text too large on its own still gets a batch of its own."""
    batches: list[list[str]] = []
    used = batch_capacity()  # forces a new batch for the first text
    for text in texts:
        cost = rule_cost(text)
        if used + cost > batch_capacity():
            batches.append([])
            used = 0
        batches[-1].append(text)
        used += cost
    return batches


def _numbered(texts: list[str]) -> str:
    lines = [f"[{i}] {' '.join(text.split())}" for i, text in enumerate(texts)]
    return "Rules:\n" + "\n".join(lines)


def batch_messages(texts: list[str]) -> list[dict]:
    """Ask for the compiled rules of these texts, numbered from 0."""
    return [{"role": "system", "content": system_prompt()},
            {"role": "user", "content": _numbered(texts)}]


def retry_messages(text: str, answer: dict | None, error: str) -> list[dict]:
    """Ask again for one text, showing the previous answer and what was wrong with it."""
    messages = batch_messages([text])
    if answer is None:
        return messages
    return [*messages,
            {"role": "assistant", "content": json.dumps({"rules": [answer]}, ensure_ascii=False)},
            {"role": "user", "content": f"That answer is invalid: {error}. "
                                        "Answer again with only the corrected JSON object."}]
