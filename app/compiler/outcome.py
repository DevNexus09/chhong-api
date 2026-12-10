"""Deterministic reading of a rule's outcome words (Rule Language §1.7, §2 Outcome words).

What these words say wins over the model's answer: the outcome is always said with
fixed words, so a plain text search is exact. Quoted values are removed first, so a
memo like "hold" can never be taken for an outcome.
"""

import re

QUOTED = re.compile(r'"[^"]*"|“[^”]*”')
DECISION_WORD = re.compile(r"\b(approve|hold|decline)\b")
DECISIONS = {"approve": "APPROVE", "hold": "HOLD", "decline": "DECLINE"}
REASON_PHRASES = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}
FREEZE_PHRASE = "freeze the account"
STOP_PHRASES = ("don't check any further rules", "do not check any further rules")
CONTINUE_PHRASE = "keep checking the rest"


def _plain(text: str) -> str:
    """Lower-case text without its quoted values, with straight apostrophes."""
    return QUOTED.sub(" ", text).replace("’", "'").lower()


def _stop(plain: str) -> bool | None:
    says_stop = any(phrase in plain for phrase in STOP_PHRASES)
    says_continue = CONTINUE_PHRASE in plain
    return says_stop if says_stop != says_continue else None


def spoken_outcome(text: str) -> dict:
    """The parts of the outcome the words settle: decision and reason (only when
    exactly one of each is said), freeze, and stop (when exactly one stop word is said)."""
    plain = _plain(text)
    decisions = {DECISIONS[word] for word in DECISION_WORD.findall(plain)}
    reasons = {code for phrase, code in REASON_PHRASES.items() if phrase in plain}
    found = {"freeze": FREEZE_PHRASE in plain}
    if len(decisions) == 1 and len(reasons) == 1:
        found = {**found, "decision": decisions.pop(), "reason": reasons.pop()}
    stop = _stop(plain)
    return found if stop is None else {**found, "stop": stop}


def apply_outcome(text: str, rule: dict) -> dict:
    """The rule with its then / stop replaced by what the words settle."""
    spoken = spoken_outcome(text)
    then = {**rule["then"], **{k: v for k, v in spoken.items() if k != "stop"}}
    return {**rule, "then": then, "stop": spoken.get("stop", rule["stop"])}
