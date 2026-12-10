"""Evaluate compiled rules (SPEC Rule Language §1.2–§1.4; Decision D1).

A fact value of None means missing or null. Nothing here ever raises on bad input:
every condition is exactly True or False.
"""

import unicodedata
from dataclasses import dataclass

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def same_type(a: object, b: object) -> bool:
    """JSON type equality: bool, int and str never equal each other (True != 1)."""
    return type(a) is type(b)


def json_equal(a: object, b: object) -> bool:
    return same_type(a, b) and a == b


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def leaf(fact: object, op: object, value: object) -> bool:
    """One comparison, exactly per RL §1.4."""
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False  # every other op is false on a missing fact, neq and not_in included
    if op in ("eq", "neq"):
        if not same_type(fact, value):
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        return type(fact) is int and type(value) is int and compare(fact, op, value)
    if op in ("in", "not_in"):
        if type(value) is not list:
            return False
        found = any(json_equal(fact, element) for element in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if type(fact) is not str or type(value) is not list:
            return False
        return any(type(e) is str and fold(e) in fold(fact) for e in value)
    return False  # unknown operator


def compare(fact: int, op: str, value: int) -> bool:
    return {"gt": fact > value, "gte": fact >= value, "lt": fact < value, "lte": fact <= value}[op]


def holds(condition: object, facts: dict) -> bool:
    """A condition tree: leaf / all / any / not (RL §1.3)."""
    if type(condition) is not dict:
        return False
    if "fact" in condition:
        return leaf(facts.get(condition["fact"]), condition.get("op"), condition.get("value"))
    if "all" in condition:
        return type(condition["all"]) is list and all(holds(c, facts) for c in condition["all"])
    if "any" in condition:
        return type(condition["any"]) is list and any(holds(c, facts) for c in condition["any"])
    if "not" in condition:
        return not holds(condition["not"], facts)
    return False


def fact_names(condition: object) -> list[str]:
    """Every fact a condition reads, in reading order, each once."""
    names: list[str] = []
    stack = [condition]
    while stack:
        node = stack.pop()
        if type(node) is not dict:
            continue
        if type(node.get("fact")) is str and node["fact"] not in names:
            names.append(node["fact"])
        children = node.get("all") or node.get("any") or ([node["not"]] if "not" in node else [])
        if type(children) is list:
            stack.extend(reversed(children))
    return names


@dataclass(frozen=True)
class Outcome:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool  # some matched DECLINE rule says freeze


def evaluate(rules: list[dict], default: dict, facts: dict) -> Outcome:
    """rules: ENABLED compiled rules, each {id, priority, when, then, stop}."""
    matched = []
    for rule in sorted(rules, key=lambda r: (r["priority"], r["id"])):  # str order = code points
        if holds(rule["when"], facts):
            matched.append(rule)
            if rule.get("stop") is True:
                break
    return combine(matched, default)


def combine(matched: list[dict], default: dict) -> Outcome:
    """Decision D1 (organizers): the strictest matched decision; the reasons of the matched
    rules with THAT decision, in evaluation order. matched_rules lists every matched rule."""
    if not matched:
        return Outcome(default["decision"], [default["reason"]], [], False)
    decision = max((r["then"]["decision"] for r in matched), key=SEVERITY.__getitem__)
    reasons = list(dict.fromkeys(r["then"]["reason"] for r in matched if r["then"]["decision"] == decision))
    if len(reasons) > 1:
        reasons = [r for r in reasons if r != "NONE"]
    freeze = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") is True for r in matched)
    return Outcome(decision, reasons, [r["id"] for r in matched], freeze)
