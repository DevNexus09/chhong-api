"""Condition grammar of RL §1.7: groups, lists, not, and leaves.

Every way of reading a text is tried: each split of a list or of "both … and …" /
"either … or …" at every separator. A reading counts only if every piece parses.
The text parses only if all readings agree on ONE condition; otherwise None.
"""

import json
import re
from functools import lru_cache
from itertools import combinations

from app.rule_parser.leaf import parse_leaf

NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
COUNT = r"(?P<n>two|three|four|five|six|seven|eight|\d+)"
ALL_INTROS = [
    rf"{COUNT} things(?: are (?:all )?true| come together| all hold| hold| are met)?: (?P<body>.+)",
    r"all of these(?: are true| hold| are met)?: (?P<body>.+)",
    r"both of these(?: hold| are true)?: (?P<body>.+)",
]
ANY_INTROS = [
    r"any one of these(?: is true| holds| is met)?: (?P<body>.+)",
    r"at least one of these(?: is true| holds)?: (?P<body>.+)",
]
AND_SEPARATORS = [r"[,;]? and on top of (?:both|all) of those ", r"; and ", r", and ", r"; ", r", ", r" and "]
OR_SEPARATORS = [r"; or ", r", or ", r"; ", r", ", r" or "]
EMPTY_ALL = r"all of an empty list of conditions (?:are|is) met, which is always true"
EMPTY_ANY = r"(?:any one|any|one) of an empty list of conditions (?:is|are) met, which is never true"


# A text opening like this extends to its very end, so it is never one item of a bare list.
SCOPE_TO_END = "|".join([r"it is not the case that ", r"both ", r"either ", *(i.split(" (?P<body>")[0] for i in ALL_INTROS + ANY_INTROS)])


MAX_SEPARATORS = 14  # 2**14 cuts at most per group


class Ambiguous(Exception):
    pass


def parse_condition(text: str, quotes: tuple[str, ...]) -> dict | None:
    try:
        found = readings(text.strip(" ,;:."), quotes, True)
    except Ambiguous:
        return None
    return json.loads(found) if found else None


@lru_cache(maxsize=4096)
def readings(text: str, quotes: tuple[str, ...], bare_and: bool) -> str | None:
    """The one reading of text as JSON, None if there is none; raises Ambiguous if two differ.

    bare_and: may text be a plain "A, B and C" list? Never inside another list's item:
    the desk never says a bare "A and B or C" (RL §1.7 Grouping)."""
    found: set[str] = set()

    def add(condition: dict | None) -> None:
        if condition is not None:
            found.add(json.dumps(condition, sort_keys=True, ensure_ascii=False))

    if re.fullmatch(EMPTY_ALL, text):
        add({"all": []})
    if re.fullmatch(EMPTY_ANY, text):
        add({"any": []})
    m = re.fullmatch(r"it is not the case that (.+)", text)
    if m:
        add(wrap("not", sub(m.group(1), quotes, bare_and=True)))
    for intro in ALL_INTROS:
        m = re.fullmatch(intro, text)
        if m:
            n = NUMBER_WORDS.get(m.groupdict().get("n") or "", None)
            n = n or (int(m.group("n")) if m.groupdict().get("n", "").isdigit() else (2 if intro.startswith("both") else None))
            add(group("all", m.group("body"), AND_SEPARATORS, n, quotes))
    for intro in ANY_INTROS:
        m = re.fullmatch(intro, text)
        if m:
            add(group("any", m.group("body"), OR_SEPARATORS, None, quotes))
    m = re.fullmatch(r"both (.+)", text)
    if m:
        add(group("all", m.group(1), [r" and "], 2, quotes))
    m = re.fullmatch(r"either (.+)", text)
    if m:
        add(group("any", m.group(1), [r",? or "], 2, quotes))
    if bare_and and not re.match(SCOPE_TO_END, text):
        add(group("all", text, AND_SEPARATORS, None, quotes, minimum=2))
    add(parse_leaf(text, list(quotes)))
    if len(found) > 1:
        raise Ambiguous(text)
    return found.pop() if found else None


def sub(text: str, quotes: tuple[str, ...], bare_and: bool = False) -> dict | None:
    found = readings(text.strip(" ,;:."), quotes, bare_and)
    return json.loads(found) if found else None


def wrap(key: str, child: dict | None) -> dict | None:
    return {key: child} if child is not None else None


def top_level_separators(text: str, separators: list[str]) -> list[tuple[int, int]]:
    """Every separator span outside parentheses; overlapping ones are all kept."""
    spans = set()
    for separator in separators:
        for m in re.finditer(separator, text):
            depth = text[:m.start()].count("(") - text[:m.start()].count(")")
            if depth == 0:
                spans.add(m.span())
    return sorted(spans)


def group(kind: str, body: str, separators: list[str], n: int | None, quotes: tuple[str, ...], minimum: int = 1) -> dict | None:
    """Every way to cut body into items at separators; all readings must agree."""
    spans = top_level_separators(body, separators)
    if len(spans) > MAX_SEPARATORS:
        raise Ambiguous(body)  # too many ways to read it: leave it to the LLM
    sizes = [n] if n else range(max(minimum, 1), len(spans) + 2)
    results: set[str] = set()
    for size in sizes:
        if size < 1 or size - 1 > len(spans):
            continue
        for cuts in combinations(spans, size - 1):
            if any(a[1] > b[0] for a, b in zip(cuts, cuts[1:])) or len(set(cuts)) < len(cuts):
                continue  # overlapping separators (", and" vs " and")
            bounds = [0] + [x for c in cuts for x in c] + [len(body)]
            items = [body[bounds[i]:bounds[i + 1]] for i in range(0, len(bounds), 2)]
            parsed = [sub(item, quotes) if item.strip(" ,;:.") else None for item in items]
            if all(p is not None for p in parsed):
                results.add(json.dumps({kind: parsed}, sort_keys=True, ensure_ascii=False))
    if len(results) > 1:
        raise Ambiguous(body)
    return json.loads(results.pop()) if results else None
