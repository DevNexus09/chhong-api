"""The outcome of a rule text (RL §1.7 outcome words, §2 "Outcome words").

The outcome is said once, completely: decision + reason, optional freeze, and stop or
continue. find_outcome() returns it and the text with the outcome removed, or None.
"""

import re

REASONS = {
    "as an account takeover": "ACCOUNT_TAKEOVER",
    "as mule activity": "MULE_ACTIVITY",
    "as a social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "as card testing": "CARD_TESTING",
    "as a dormant reactivation": "DORMANT_REACTIVATION",
    "with no fraud reason": "NONE",
}
REASON_ALT = "|".join(re.escape(r) for r in REASONS)

DECISION_WORD = re.compile(r"\b(approve|hold|decline) it\b")
DECISION_REASON = re.compile(
    rf"(?:,\s*)?(?:then\s+)?\b(approve|hold|decline) it(?: for the analysts)?,?\s+({REASON_ALT})\b")
REASON_ANYWHERE = re.compile(rf"\b(?:{REASON_ALT})\b")
FREEZE = re.compile(r"(?:,\s*)?(?:\band\s+)?\bfreeze the account\b")
STOP = re.compile(r"(?:[,.]\s*)?(?:\band\s+)?(?:once that matches,\s*)?(?:then\s+)?\b(?:don't|do not) check any further rules\b")
CONTINUE = re.compile(r"(?:[,.]\s*)?(?:\band\s+)?(?:then\s+)?\bkeep checking the rest\b")
LEFTOVER = re.compile(r"\b(?:freeze|further rules|checking the rest|approve it|hold it|decline it)\b")


def find_outcome(masked: str) -> tuple[dict, bool, str] | None:
    """masked: normalised text with quotes masked. Returns (then, stop, condition text)."""
    if len(DECISION_WORD.findall(masked)) != 1 or len(REASON_ANYWHERE.findall(masked)) != 1:
        return None
    match = DECISION_REASON.search(masked)
    if not match or len(FREEZE.findall(masked)) > 1:
        return None
    stops, continues = STOP.findall(masked), CONTINUE.findall(masked)
    if len(stops) + len(continues) != 1:
        return None
    decision = match.group(1).upper()
    freeze = bool(FREEZE.search(masked))
    if freeze and decision != "DECLINE":
        return None  # freeze is only ever said on DECLINE rules
    rest = DECISION_REASON.sub(" ", masked, count=1)
    rest = FREEZE.sub(" ", rest, count=1)
    rest = (STOP if stops else CONTINUE).sub(" ", rest, count=1)
    if LEFTOVER.search(rest):
        return None
    then = {"decision": decision, "reason": REASONS[match.group(2)], "freeze": freeze}
    return then, bool(stops), rest
