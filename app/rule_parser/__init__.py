"""Deterministic English → compiled rule parser (RL §1.7 + §2). Precision over coverage.

    parse(text) -> {"when", "then": {"decision", "reason", "freeze"}, "stop"} | None

None whenever any phrase isn't matched with certainty or more than one reading fits:
a wrong rule is worse than None, because None falls back to the LLM compiler.
"""

from app.rule_parser.conditions import parse_condition
from app.rule_parser.outcome import find_outcome
from app.rule_parser.text import mask_quotes, normalise, tidy


def parse(text: str) -> dict | None:
    try:
        masked, quotes = mask_quotes(text)
        outcome = find_outcome(normalise(masked))
        if outcome is None:
            return None
        then, stop, rest = outcome
        when = parse_condition(tidy(rest), tuple(quotes))
    except (ValueError, RecursionError):
        return None
    if when is None:
        return None
    return {"when": when, "then": then, "stop": stop}
