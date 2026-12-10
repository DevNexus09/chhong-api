"""One comparison ("leaf") of a rule text → {"fact", "op", "value"} or None (RL §1.4, §1.7).

Order: fixed yes/no sentences (VERBAL_EQ), then exactly one comparator is located,
cut out of the text (the fact phrase keeps "#" where the value was), and the fact
phrase is resolved by facts.resolve().
"""

import re

from app.features import Where
from app.rule_parser import facts

N = r"-?\d+"
UNIT = r"(?: (?:taka|minutes ago|days ago|minutes|days|times|percent))?"
SLOT = r"⟦\d+⟧"

ENUMS: dict[str, dict[str, str]] = {
    "event.rail": {w.lower(): w for w in ("NPSB", "BEFTN", "RTGS", "INTERNAL")},
    "event.customer.segment": {
        "student": "STUDENT", "students": "STUDENT", "salaried": "SALARIED", "salaried customers": "SALARIED",
        "business": "BUSINESS", "business customers": "BUSINESS", "elderly": "ELDERLY",
        "elderly customers": "ELDERLY", "expat family": "EXPAT_FAMILY", "expat families": "EXPAT_FAMILY",
        "expat_family": "EXPAT_FAMILY", "general": "GENERAL", "general customers": "GENERAL",
        "salaried customer": "SALARIED", "business customer": "BUSINESS", "elderly customer": "ELDERLY",
        "general customer": "GENERAL"},
    "event.customer.age_band": {b: b for b in ("18-25", "26-35", "36-45", "46-59", "60+")},
    "event.entry_mode": {"online": "ONLINE", "pos": "POS", "at a point of sale": "POS", "point of sale": "POS"},
    "event.verdict": {"fraud": "FRAUD", "legit": "LEGIT"},
}

# (sentence, fact, value): a whole leaf that means fact == value
VERBAL_EQ: list[tuple[str, str, object]] = [
    (r"(?:it's|it is) a transfer to a payee (?:they|this customer|the customer) (?:have|has) never paid before",
     "counterparty.is_new", True),
    (r"the payee is new", "counterparty.is_new", True),
    (r"the (?:bank's )?analysts have (?:already )?confirmed (?:this|the) payee as a fraudster", "counterparty.confirmed_fraud", True),
    (r"the (?:payment|transfer|cash-out) was made in the customer's home (?:city|district)", "txn.geo_is_home", True),
    (r"the card was used online", "event.entry_mode", "ONLINE"),
    (r"the card was used (?:in person )?at a point of sale", "event.entry_mode", "POS"),
    (r"the login (?:worked|succeeded)", "event.success", True),
    (r"the login failed", "event.success", False),
    (r"the customer is aged 60 or more", "event.customer.age_band", "60+"),
]
VERBAL_ENUM = [  # sentence with one enum word
    (r"(?:the transfer|it) (?:is|was) sent by (npsb|beftn|rtgs|internal)", "event.rail"),
    (r"the customer is aged (18-25|26-35|36-45|46-59)", "event.customer.age_band"),
    (r"the customer is (?:a|an) (student|salaried customer|business customer|elderly customer|general customer)",
     "event.customer.segment"),
    (r"the customer is in the (student|salaried|business|elderly|expat family|general) segment", "event.customer.segment"),
]
VERBAL_STRING = [  # sentence ending in one quoted value
    (rf"the bill is of the category ({SLOT})", "event.biller_category"),
    (rf"the merchant is of the category ({SLOT})", "event.merchant.category"),
]


def parse_leaf(text: str, quotes: list[str]) -> dict | None:
    for pattern, fact, value in VERBAL_EQ:
        if re.fullmatch(pattern, text):
            return {"fact": fact, "op": "eq", "value": value}
    for pattern, fact in VERBAL_ENUM:
        m = re.fullmatch(pattern, text)
        if m:
            return {"fact": fact, "op": "eq", "value": ENUMS[fact][m.group(1)]}
    for pattern, fact in VERBAL_STRING:
        m = re.fullmatch(pattern, text)
        if m:
            return {"fact": fact, "op": "eq", "value": slot_value(m.group(1), quotes)}
    return comparison(text, quotes)


def slot_value(slot: str, quotes: list[str]) -> str:
    return quotes[int(slot.strip("⟦⟧"))]


# ---- comparisons -----------------------------------------------------------------

NUMERIC = [  # (pattern, op); each keeps its unit in the phrase
    (rf"\bno more than ({N})({UNIT})", "lte"),
    (rf"\bat least ({N})({UNIT})", "gte"),
    (rf"\bmore than ({N})({UNIT})", "gt"),
    (rf"\bless than ({N})({UNIT})", "lt"),
    (rf"(?<![\w-])({N})({UNIT}) or more\b", "gte"),
    (rf"(?<![\w-])({N})({UNIT}) or less\b", "lte"),
]
AMOUNT_FILTERS = {("gte", 10000), ("lte", 100)}  # the only amount filters the table defines


def comparison(text: str, quotes: list[str]) -> dict | None:
    """Exactly one comparator, and its fact phrase must resolve to exactly one keyword."""
    numeric = numeric_comparators(text)
    filters = [f for f in numeric if is_filter(text, f)]
    mains = [f for f in numeric if not is_filter(text, f)]
    if len(filters) > 1:
        return None
    amount_filter = None
    if filters:
        f = filters[0]
        if (f["op"], f["value"]) not in AMOUNT_FILTERS:
            return None
        amount_filter = Where("amount", f["op"], f["value"])
        text = cut(text, f["span"], "", f["of_span"])
        mains = numeric_comparators(text)
    if mains:
        if len(mains) != 1:
            return None
        m = mains[0]
        fact = facts.resolve(clean(cut(text, m["span"], "#" + m["unit"])), amount_filter)
        return {"fact": fact, "op": m["op"], "value": m["value"]} if fact else None
    results = []
    for op, raw, span, unit in other_comparators(text):
        fact = facts.resolve(clean(text[:span[0]] + f" is #{unit} " + text[span[1]:]), amount_filter)
        value = typed_value(fact, op, raw, quotes) if fact else INVALID
        if value is not INVALID:
            results.append({"fact": fact, "op": op, "value": value})
    unique = {repr(r) for r in results}
    return results[0] if len(unique) == 1 else None


def numeric_comparators(text: str) -> list[dict]:
    found, taken = [], [False] * len(text)
    for pattern, op in NUMERIC:
        for m in re.finditer(pattern, text):
            if any(taken[m.start():m.end()]):
                continue
            for i in range(m.start(), m.end()):
                taken[i] = True
            found.append({"op": op, "value": int(m.group(1)), "unit": m.group(2), "span": (m.start(), m.end())})
    return found


def is_filter(text: str, comparator: dict) -> bool:
    """'transfers of at least 10000 taka': a comparator right after 'of'/'worth' is a filter."""
    before = text[:comparator["span"][0]]
    m = re.search(r"\b(?:each )?(?:of|worth)\s+$", before)
    comparator["of_span"] = (m.start(), comparator["span"][0]) if m else None
    return m is not None


def cut(text: str, span: tuple[int, int], replacement: str, also: tuple[int, int] | None = None) -> str:
    if also:
        text = text[:also[0]] + " " * (also[1] - also[0]) + text[also[1]:]
    return text[:span[0]] + f" {replacement} " + text[span[1]:]


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" ,")


VALUE = rf"(?:the number ({N})|the string ({SLOT})|({SLOT})|({N})|(true|false|null)|([a-z0-9+_ -]+?))"
OTHER = [  # (pattern matched from a copula to the END of the leaf, op)
    (r"is missing or null", "is_missing"),
    (r"is one of an empty list of values, which is never true", "in_empty"),
    (r"is none of an empty list of values, which is always true", "not_in_empty"),
    (r"contains any of these, ignoring case: (.+)", "contains_any"),
    (r"is none of(?: these:)? (.+)", "not_in"),
    (r"is one of(?: these:)? (.+)", "in"),
    (rf"(?:is not equal to|is something other than) {VALUE}", "neq"),
    (rf"(?:is equal to|is|equals|was) (?:the number )?({N})({UNIT})", "eq_number"),
    (rf"(?:is equal to|is|equals|was) {VALUE}", "eq"),
]


def other_comparators(text: str) -> list[tuple[str, object, tuple[int, int], str]]:
    """Every (op, raw value, span, unit) that reads from some copula to the end of the leaf."""
    found = []
    for start in [m.start() for m in re.finditer(r"\b(?:is|equals|was|contains)\b", text)]:
        for pattern, op in OTHER:
            m = re.fullmatch(pattern, text[start:])
            if not m:
                continue
            span = (start, len(text))
            if op == "is_missing":
                found.append(("is_missing", None, span, ""))
            elif op in ("in_empty", "not_in_empty"):
                found.append((op[:-6], [], span, ""))
            elif op == "eq_number":
                found.append(("eq", int(m.group(1)), span, m.group(2)))
            elif op in ("eq", "neq"):
                found.append((op, m.groups(), span, ""))
            else:
                found.append((op, m.group(1), span, ""))
    return found


INVALID = object()


def typed_value(fact: str, op: str, raw, quotes: list[str]):
    if op == "is_missing":
        return None
    if op in ("in", "not_in", "contains_any"):
        if isinstance(raw, list):
            return raw
        items = split_items(raw)
        values = [item_value(fact, i, quotes) for i in items]
        if INVALID in values or (op == "contains_any" and not all(type(v) is str for v in values)):
            return INVALID
        return values
    if type(raw) is int:
        return raw
    number, string_slot, slot, plain_number, literal, word = raw
    if number is not None or plain_number is not None:
        return int(number if number is not None else plain_number)
    if string_slot or slot:
        return slot_value(string_slot or slot, quotes)
    if literal:
        return {"true": True, "false": False, "null": None}[literal]
    return ENUMS.get(fact, {}).get(word.strip(), INVALID)


def split_items(raw: str) -> list[str]:
    raw = re.sub(r",? (?:and|or) (?=[^,]*$)", ", ", raw.strip())
    return [i.strip() for i in raw.split(",")]


def item_value(fact: str, item: str, quotes: list[str]):
    if re.fullmatch(SLOT, item):
        return slot_value(item, quotes)
    if re.fullmatch(N, item):
        return int(item)
    if item in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[item]
    return ENUMS.get(fact, {}).get(item, INVALID)
