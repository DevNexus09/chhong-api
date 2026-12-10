"""Deterministic rule parser (app/rule_parser): precision first.

- Every text of app/compiler/seed_cache.json (Night 0 + our scenario texts) parses to its form exactly.
- 30 paraphrases of our own: each parses exactly, or (where marked AMBIGUOUS) to None.
- tests/compiler_cases.json (session B's), if present: anything parsed must be correct.
"""

import json
from pathlib import Path

import pytest

from app.rule_parser import parse

KNOWN = json.loads((Path(__file__).parents[1] / "app" / "compiler" / "seed_cache.json").read_text())
AMBIGUOUS = None  # the parser must answer None: more than one keyword fits, or a phrase is unclear


def then(decision, reason, freeze=False):
    return {"decision": decision, "reason": reason, "freeze": freeze}


def leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


OUT = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"

PARAPHRASES = [
    ("When the amount is more than 75000 Taka, decline it as an account takeover and keep checking the rest.",
     {"when": leaf("event.amount", "gt", 75000), "then": then("DECLINE", "ACCOUNT_TAKEOVER"), "stop": False}),
    ("If the amount is less than 10 Taka, hold it for the analysts as card testing, and don't check any further rules.",
     {"when": leaf("event.amount", "lt", 10), "then": then("HOLD", "CARD_TESTING"), "stop": True}),
    ("Approve it with no fraud reason and keep checking the rest if the amount is 100 Taka or less.",
     {"when": leaf("event.amount", "lte", 100), "then": then("APPROVE", "NONE"), "stop": False}),
    ("If the customer's latest password reset was 20 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": leaf("f.mins_since_reset", "lte", 20), "then": then("HOLD", "ACCOUNT_TAKEOVER"), "stop": False}),
    ("If the customer's latest failed login was less than 3 minutes ago, decline it as an account takeover, freeze the account, and don't check any further rules.",
     {"when": leaf("f.mins_since_fail", "lt", 3), "then": then("DECLINE", "ACCOUNT_TAKEOVER", True), "stop": True}),
    ("If this account made 3 or more " + OUT + " in the 25 minutes before this one, hold it for the analysts as mule activity, and keep checking the rest.",
     {"when": leaf("f.out_count_25m", "gte", 3), "then": then("HOLD", "MULE_ACTIVITY"), "stop": False}),
    ("If this account made more than 6 " + OUT + " in the 60 minutes before this one, decline it as mule activity, and don't check any further rules.",
     {"when": leaf("f.out_cnt_60m", "gt", 6), "then": then("DECLINE", "MULE_ACTIVITY"), "stop": True}),
    ("Hold it for the analysts as an account takeover and keep checking the rest when the customer has failed to log in 4 or more times in the 60 minutes before this event.",
     {"when": leaf("f.failed_logins_60m", "gte", 4), "then": then("HOLD", "ACCOUNT_TAKEOVER"), "stop": False}),
    ("If there were 3 or more failed logins in the 30 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest.",
     AMBIGUOUS),  # no key: failed_logins_30m (customer) and dev_fail_30m (device) both fit
    ("If the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the 60 minutes before this one add up to more than 40000 Taka, hold it for the analysts as mule activity, and keep checking the rest.",
     {"when": leaf("f.out_sum_60m", "gt", 40000), "then": then("HOLD", "MULE_ACTIVITY"), "stop": False}),
    ("If the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the 30 minutes before this one add up to 30000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.",
     AMBIGUOUS),  # says neither "including" nor "not counting this one": out_sum_30m or out_sum_30m_inc
    ("If the memo is one of these: \"gift\", \"Loan\", decline it as a social engineering scam and keep checking the rest.",
     {"when": leaf("event.memo", "in", ["gift", "Loan"]), "then": then("DECLINE", "SOCIAL_ENGINEERING_SCAM"), "stop": False}),
    ("If the memo contains any of these, ignoring case: \"টাকা দিন\", \"OTP\", hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"when": leaf("event.memo", "contains_any", ["টাকা দিন", "OTP"]), "then": then("HOLD", "SOCIAL_ENGINEERING_SCAM"), "stop": False}),
    ("If the transfer rail is one of these: RTGS, decline it as mule activity and don't check any further rules.",
     {"when": leaf("event.rail", "in", ["RTGS"]), "then": then("DECLINE", "MULE_ACTIVITY"), "stop": True}),
    ("If the transfer was sent by BEFTN and the amount is at least 9000 Taka, hold it for the analysts as mule activity, and keep checking the rest.",
     {"when": {"all": [leaf("event.rail", "eq", "BEFTN"), leaf("event.amount", "gte", 9000)]},
      "then": then("HOLD", "MULE_ACTIVITY"), "stop": False}),
    ("Decline it as a social engineering scam and keep checking the rest when both the customer's segment is elderly customers and it's a transfer to a payee the customer has never paid before.",
     {"when": {"all": [leaf("event.customer.segment", "eq", "ELDERLY"), leaf("counterparty.is_new", "eq", True)]},
      "then": then("DECLINE", "SOCIAL_ENGINEERING_SCAM"), "stop": False}),
    ("If either the customer is aged 18-25 or the customer's segment is students, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"when": {"any": [leaf("event.customer.age_band", "eq", "18-25"), leaf("event.customer.segment", "eq", "STUDENT")]},
      "then": then("HOLD", "SOCIAL_ENGINEERING_SCAM"), "stop": False}),
    ("If it is not the case that the payment was made in the customer's home city, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": {"not": leaf("txn.geo_is_home", "eq", True)}, "then": then("HOLD", "ACCOUNT_TAKEOVER"), "stop": False}),
    ("If the merchant's category is not equal to \"GROCERY\" and the card was used online, hold it for the analysts as card testing, and keep checking the rest.",
     {"when": {"all": [leaf("event.merchant.category", "neq", "GROCERY"), leaf("event.entry_mode", "eq", "ONLINE")]},
      "then": then("HOLD", "CARD_TESTING"), "stop": False}),
    ("If the payee's bank is missing or null, decline it as mule activity and keep checking the rest.",
     {"when": leaf("event.counterparty.bank", "is_missing", None), "then": then("DECLINE", "MULE_ACTIVITY"), "stop": False}),
    ("If the hour on a clock in Dhaka is less than 5, and the amount is at least 20000 Taka, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": {"all": [leaf("txn.hour", "lt", 5), leaf("event.amount", "gte", 20000)]},
      "then": then("HOLD", "ACCOUNT_TAKEOVER"), "stop": False}),
    ("If the customer was last active more than 400 days before tonight, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     {"when": leaf("event.customer.last_active_days", "gt", 400), "then": then("DECLINE", "DORMANT_REACTIVATION", True), "stop": True}),
    ("If the amount is at least 300 percent of the customer's average monthly outgoing amount, hold it for the analysts as a dormant reactivation, and keep checking the rest.",
     {"when": leaf("txn.amount_pct_of_monthly_avg", "gte", 300), "then": then("HOLD", "DORMANT_REACTIVATION"), "stop": False}),
    ("If the customer added this payee as a beneficiary 10 minutes ago or less, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"when": leaf("counterparty.mins_since_beneficiary_add", "lte", 10), "then": then("HOLD", "SOCIAL_ENGINEERING_SCAM"), "stop": False}),
    ("Hold it for the analysts as card testing and keep checking the rest when the same card made 3 or more card payments in the 15 minutes before this one.",
     {"when": leaf("f.card_txn_15m", "gte", 3), "then": then("HOLD", "CARD_TESTING"), "stop": False}),
    ("If the payee account received transfers from 4 or more different accounts in the 15 minutes before this one, including this one, decline it as mule activity, and don't check any further rules.",
     {"when": leaf("f.senders_15m", "gte", 4), "then": then("DECLINE", "MULE_ACTIVITY"), "stop": True}),
    ("If the customer's risk score is at least 70, decline it as an account takeover and don't check any further rules.",
     {"when": leaf("unknown.*", "gte", 70), "then": then("DECLINE", "ACCOUNT_TAKEOVER"), "stop": True}),
    ("Decline it as mule activity and don't check any further rules when all of these are true: the amount is at least 1000 Taka, the payee's account is none of these: \"A-1\", \"A-2\", and the transfer is sent by INTERNAL.",
     {"when": {"all": [leaf("event.amount", "gte", 1000), leaf("event.counterparty.account_id", "not_in", ["A-1", "A-2"]),
                       leaf("event.rail", "eq", "INTERNAL")]}, "then": then("DECLINE", "MULE_ACTIVITY"), "stop": True}),
    ("If whether the login worked equals the string \"true\", approve it with no fraud reason and keep checking the rest.",
     {"when": leaf("event.success", "eq", "true"), "then": then("APPROVE", "NONE"), "stop": False}),
    ("If the amount is something other than the number 500, block it as mule activity and don't check any further rules.",
     AMBIGUOUS),  # "block" is never an outcome word
]


@pytest.mark.parametrize("text,expected", list(KNOWN.items()), ids=[f"stub{i}" for i in range(len(KNOWN))])
def test_every_seed_text_parses_exactly(text, expected):
    assert parse(text) == expected


def same(got, expected) -> bool:
    """Exact JSON equality (types too); expected fact "unknown.*" accepts any unknown.<name>."""
    if isinstance(expected, dict) and isinstance(got, dict):
        if expected.get("fact") == "unknown.*":
            return str(got.get("fact", "")).startswith("unknown.") and same(
                {k: v for k, v in got.items() if k != "fact"}, {k: v for k, v in expected.items() if k != "fact"})
        return got.keys() == expected.keys() and all(same(got[k], expected[k]) for k in expected)
    if isinstance(expected, list) and isinstance(got, list):
        return len(got) == len(expected) and all(same(g, e) for g, e in zip(got, expected))
    return type(got) is type(expected) and got == expected


def test_thirty_paraphrases():
    assert len(PARAPHRASES) == 30
    wrong = [(text, parse(text), expected) for text, expected in PARAPHRASES
             if not (parse(text) is None if expected is None else same(parse(text), expected))]
    assert not wrong, "\n".join(f"{t}\n  got {g}\n  expected {e}" for t, g, e in wrong)


CASES = Path(__file__).parent / "compiler_cases.json"


@pytest.mark.skipif(not CASES.exists(), reason="session B's corpus is not here")
def test_compiler_cases_precision_is_100_percent():
    data = json.loads(CASES.read_text())
    cases = data.get("night0", []) + data.get("cases", [])
    parsed = [(c["id"], parse(c["text"]), c["expected"]) for c in cases]
    wrong = [cid for cid, got, expected in parsed if got is not None and not same(got, expected)]
    covered = sum(got is not None for _, got, _ in parsed)
    print(f"\ncompiler_cases.json: parsed {covered}/{len(cases)}, wrong {len(wrong)}")
    assert not wrong, wrong


MUST_BE_NONE = [
    # outcome problems
    "If the amount is at least 5000 Taka, hold it for the analysts as card testing.",  # no stop/continue said
    "If the amount is at least 5000 Taka, hold it for the analysts as card testing, decline it as mule activity, and keep checking the rest.",
    "If the amount is at least 5000 Taka, hold it for the analysts as card testing, freeze the account, and keep checking the rest.",
    "If the amount is at least 5000 Taka, reject it as card testing, and keep checking the rest.",
    # vague or undefined wording
    "If the amount is over 5000 Taka, hold it for the analysts as card testing, and keep checking the rest.",
    "If the amount is about 5000 Taka, hold it for the analysts as card testing, and keep checking the rest.",
    "If the customer seems nervous, hold it for the analysts as a social engineering scam, and keep checking the rest.",
    # a fact phrase two keywords fit, or none does
    "If the number of transfers from this account in the 60 minutes before this one is at least 3, hold it for the analysts as mule activity, and keep checking the rest.",  # no such feature
    "If the payee account received transfers from 3 or more different accounts in the 60 minutes before this one, hold it for the analysts as mule activity, and keep checking the rest.",
    "If this account made 2 or more outgoing payments in the 10 minutes before this one, hold it for the analysts as mule activity, and keep checking the rest.",  # kinds not said
    # a value that doesn't fit
    "If the transfer rail is one of these: SWIFT, decline it as mule activity and keep checking the rest.",
    "If the memo is rent, decline it as mule activity and keep checking the rest.",  # unquoted open text
    # grouping that is never used
    "If the amount is at least 5000 Taka and the memo is \"x\" or the payee is new, hold it for the analysts as mule activity, and keep checking the rest.",
]


@pytest.mark.parametrize("text", MUST_BE_NONE)
def test_unclear_texts_give_none(text):
    assert parse(text) is None
