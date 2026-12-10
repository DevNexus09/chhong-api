"""The deterministic parser on session D's blind corpus (tests/rule_corpus.json, 70 texts).

Precision must be 100%: every text the parser answers must match the expected rule
exactly. None is allowed (it falls back to the LLM); coverage is reported, not required.
A fact the keyword table doesn't define (the corpus writes e.g. "f.risk_score") matches
any undefined fact the parser gives (it writes "unknown.<name>").
"""

import json
from pathlib import Path

from app.features import BUILT_INS, FEATURES
from app.rule_parser import parse

CORPUS = json.loads((Path(__file__).parent / "rule_corpus.json").read_text())
MIN_COVERAGE = 31  # parsed texts today; a drop means a parser regression


def defined(fact: str) -> bool:
    return fact in FEATURES or fact in BUILT_INS or fact.startswith("event.")


def same(got, expected) -> bool:
    """Exact JSON equality (types included); an undefined expected fact matches any undefined fact."""
    if isinstance(expected, dict) and isinstance(got, dict):
        if "fact" in expected and not defined(expected["fact"]):
            rest = {k: v for k, v in expected.items() if k != "fact"}
            return isinstance(got.get("fact"), str) and not defined(got["fact"]) and same(
                {k: v for k, v in got.items() if k != "fact"}, rest)
        return got.keys() == expected.keys() and all(same(got[k], expected[k]) for k in expected)
    if isinstance(expected, list) and isinstance(got, list):
        return len(got) == len(expected) and all(same(g, e) for g, e in zip(got, expected))
    return type(got) is type(expected) and got == expected


def test_corpus_has_70_texts():
    assert len(CORPUS) == 70


def test_parser_is_never_wrong_on_the_corpus():
    answers = [(case, parse(case["text"])) for case in CORPUS]
    wrong = [(case["text"], got, case["expected"]) for case, got in answers
             if got is not None and not same(got, case["expected"])]
    covered = sum(got is not None for _, got in answers)
    print(f"\nrule_corpus.json: parser answered {covered}/{len(CORPUS)}, wrong {len(wrong)}")
    assert not wrong, "\n".join(f"{t}\n  got {g}\n  expected {e}" for t, g, e in wrong)
    assert covered >= MIN_COVERAGE
