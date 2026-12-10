"""Shape a model's answer into a compiled rule and check it (Rule Language §1.1–§1.4).

normalize() never raises; validate() returns an error message or None;
unlisted_facts() names facts that are neither a §2 keyword nor "unknown.*".
"""

from app.compiler.keywords import is_listed

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
           "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
NUMERIC_OPS = {"gt", "gte", "lt", "lte"}
MAX_GROUP_DEPTH = 5
SCALAR_TYPES = (str, int, bool, type(None))


# ---------------------------------------------------------------- normalize

def _normalize_condition(condition):
    """is_missing gets value null; an all / any of one child is that child (same
    meaning); groups are rebuilt; anything else is kept as is."""
    if not isinstance(condition, dict):
        return condition
    for group in ("all", "any"):
        children = condition.get(group)
        if isinstance(children, list) and len(condition) == 1:
            if len(children) == 1:
                return _normalize_condition(children[0])
            return {group: [_normalize_condition(c) for c in children]}
    if "not" in condition:
        return {**condition, "not": _normalize_condition(condition["not"])}
    if condition.get("op") == "is_missing":
        return {**condition, "value": None}
    return condition


def _upper(value):
    return value.strip().upper() if isinstance(value, str) else value


def normalize(answer: dict) -> dict:
    """{when, then {decision, reason, freeze}, stop} from a model's JSON answer.
    freeze that is not said is false."""
    then = answer.get("then") if isinstance(answer.get("then"), dict) else {}
    return {
        "when": _normalize_condition(answer.get("when")),
        "then": {"decision": _upper(then.get("decision")),
                 "reason": _upper(then.get("reason")),
                 "freeze": then.get("freeze", False)},
        "stop": answer.get("stop"),
    }


# ---------------------------------------------------------------- validate

def _value_error(op: str, value) -> str | None:
    if op in NUMERIC_OPS and type(value) is not int:
        return f"{op} needs an integer value, got {value!r}"
    if op in ("in", "not_in"):
        if not isinstance(value, list) or not all(isinstance(v, SCALAR_TYPES) for v in value):
            return f"{op} needs a list of strings, numbers, booleans or null, got {value!r}"
    if op == "contains_any":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return f"contains_any needs a list of strings, got {value!r}"
    if op in ("eq", "neq") and not isinstance(value, SCALAR_TYPES):
        return f"{op} needs a string, integer, boolean or null, got {value!r}"
    return None


def _leaf_error(leaf: dict) -> str | None:
    if set(leaf) != {"fact", "op", "value"}:
        return f"a leaf has exactly fact, op and value, got keys {sorted(leaf)}"
    if not isinstance(leaf["fact"], str) or not leaf["fact"]:
        return f"fact must be a keyword string, got {leaf['fact']!r}"
    if leaf["op"] not in OPS:
        return f"unknown operator {leaf['op']!r}"
    return _value_error(leaf["op"], leaf["value"])


def condition_error(condition, depth: int = 0) -> str | None:
    """Why the condition is not valid, or None. depth counts enclosing groups."""
    if not isinstance(condition, dict):
        return f"a condition must be an object, got {condition!r}"
    group = next((g for g in ("all", "any", "not") if g in condition), None)
    if group is None:
        return _leaf_error(condition)
    if len(condition) != 1:
        return f"a {group} group has no other keys, got {sorted(condition)}"
    if depth + 1 > MAX_GROUP_DEPTH:
        return f"nesting deeper than {MAX_GROUP_DEPTH} groups"
    children = [condition["not"]] if group == "not" else condition[group]
    if not isinstance(children, list):
        return f"{group} needs a list of conditions"
    return next((e for c in children if (e := condition_error(c, depth + 1))), None)


def then_error(then: dict) -> str | None:
    if then["decision"] not in DECISIONS:
        return f"decision must be one of {sorted(DECISIONS)}, got {then['decision']!r}"
    if then["reason"] not in REASONS:
        return f"reason must be one of {sorted(REASONS)}, got {then['reason']!r}"
    if type(then["freeze"]) is not bool:
        return f"freeze must be true or false, got {then['freeze']!r}"
    if then["freeze"] and then["decision"] != "DECLINE":
        return "freeze can only be true on a DECLINE"
    return None


def validate(rule: dict) -> str | None:
    """Why the normalized rule is not a valid compiled rule, or None."""
    if type(rule["stop"]) is not bool:
        return f"stop must be true or false, got {rule['stop']!r}"
    return condition_error(rule["when"]) or then_error(rule["then"])


def facts_of(condition) -> list[str]:
    """Every fact a valid condition reads, in order."""
    if "fact" in condition:
        return [condition["fact"]]
    if "not" in condition:
        return facts_of(condition["not"])
    return [fact for child in next(iter(condition.values())) for fact in facts_of(child)]


def unlisted_facts(rule: dict) -> list[str]:
    """Facts of a valid rule that are not keywords of the table nor "unknown.*"."""
    return [fact for fact in facts_of(rule["when"]) if not is_listed(fact)]
