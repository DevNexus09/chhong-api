"""G2 pipeline over HTTP (PS §10.1–§10.5): each step, holds, verdicts, INTERNAL, freeze.

Rule texts are in app/compiler/seed_cache.json (and the parser reads them):
HOLD_5000   hold every amount ≥ 5000 (SOCIAL_ENGINEERING_SCAM, continue)
MULE_X666   decline + freeze transfers to X-666 (MULE_ACTIVITY, stop)
LOTTERY     decline memos containing "lottery" (SOCIAL_ENGINEERING_SCAM, continue)
CONFIRMED   decline transfers to a confirmed-fraud payee (MULE_ACTIVITY, stop)
"""

from tests.helpers import (
    ACK, http, login, rules_update, ruleset, run, salary, session_start, transfer, unique, verdict,
)

HOLD_5000 = "If the amount is at least 5000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest."
MULE_X666 = "If the payee's account is one of these: \"X-666\", decline it as mule activity, freeze the account, and don't check any further rules."
LOTTERY = "If the memo contains any of these, ignoring case: \"lottery\", decline it as a social engineering scam, and keep checking the rest."
CONFIRMED = "If the bank's analysts have confirmed the payee as a fraudster, decline it as mule activity, and don't check any further rules."


def night(events_after_start: list, rules: dict | None = None, capacity: int = 5) -> list[dict]:
    """Runs one night in seq order (seq 1 = SESSION_START); returns the bodies after it."""
    async def scenario():
        sid = unique()
        async with http() as client:
            start = await client.post("/decide", json=session_start(sid, rules=rules, capacity=capacity))
            assert start.status_code == 200 and start.json() == ACK
            bodies = []
            for seq, build in enumerate(events_after_start, start=2):
                response = await client.post("/decide", json=build(sid, seq))
                assert response.status_code == 200, response.text
                bodies.append(response.json())
            return bodies
    return run(scenario())


def internal(amount: int, to: str = "A-2", minute: int = 2):
    def build(sid, seq):
        event = transfer(sid, seq, amount=amount, minute=minute, rail="INTERNAL")
        event["counterparty"]["account_id"] = to
        return event
    return build


def pay(amount: int, minute: int = 2, **extra):
    return lambda sid, seq: transfer(sid, seq, amount=amount, minute=minute, **extra)


def credit(amount: int, account: str = "A-2"):
    return lambda sid, seq: salary(sid, seq, amount, account)


def judge(ref_seq: int, value: str):
    return lambda sid, seq: verdict(sid, seq, ref_seq, value)


def to_payee(payee: str, amount: int = 1000):
    def build(sid, seq):
        event = transfer(sid, seq, amount=amount)
        event["counterparty"]["account_id"] = payee
        return event
    return build


def summary(body: dict) -> tuple:
    return body["decision"], body["reason_codes"], body["matched_rules"], body["actions"], body["balance_after"]


# ---- steps 1–3 -------------------------------------------------------------------


def test_step1_money_in_is_credited_approve_none_no_facts():
    (body,) = night([credit(500)], ruleset(HOLD_5000))
    assert summary(body) == ("APPROVE", ["NONE"], [], [], 1500)
    assert body["facts"] == {} and body["explanation"]


def test_step3_insufficient_funds_changes_nothing():
    small = lambda sid, seq: {**transfer(sid, seq, amount=1001), "account_id": "A-2"}
    after = lambda sid, seq: {**transfer(sid, seq, amount=1000), "account_id": "A-2"}
    declined, approved = night([small, after])
    assert summary(declined) == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 1000)
    assert summary(approved) == ("APPROVE", ["NONE"], [], [], 0)  # equal to balance is enough


def test_no_rule_matches_gives_default_and_debits():
    (body,) = night([pay(1000)], ruleset(HOLD_5000))
    assert summary(body) == ("APPROVE", ["NONE"], [], [], 79000)


def test_default_decision_comes_from_the_ruleset():
    (body,) = night([pay(1000)], ruleset(default=("HOLD", "MULE_ACTIVITY")))
    assert summary(body) == ("HOLD", ["MULE_ACTIVITY"], [], [], 79000)


def test_unknown_rule_text_never_matches():
    (body,) = night([pay(9000)], ruleset("If the risk score is 90 or more, decline it as card testing, and don't check any further rules."))
    assert summary(body) == ("APPROVE", ["NONE"], [], [], 71000)


# ---- step 4 + combine, step 6 freeze, step 2 frozen ------------------------------


def test_freeze_then_frozen_then_money_in_still_credited():
    bodies = night([to_payee("X-666"), pay(100), credit(700, "A-1")], ruleset(MULE_X666, HOLD_5000))
    frozen, after, salary_in = bodies
    assert summary(frozen) == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"], [{"type": "FREEZE", "account_id": "A-1"}], 80000)
    assert summary(after) == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 80000)
    assert summary(salary_in) == ("APPROVE", ["NONE"], [], [], 80700)


def test_decline_without_freeze_has_no_action_and_combines_with_hold():
    (body,) = night([pay(6000, memo="LOTTERY win")], ruleset(HOLD_5000, LOTTERY))
    assert summary(body) == ("DECLINE", ["SOCIAL_ENGINEERING_SCAM"], ["R-1", "R-2"], [], 80000)


def test_rules_update_replaces_the_ruleset_for_later_seqs():
    update = lambda sid, seq: rules_update(sid, seq, ruleset())
    held, ack, approved = night([pay(6000), update, pay(6000)], ruleset(HOLD_5000))
    assert held["decision"] == "HOLD" and ack == ACK
    assert summary(approved) == ("APPROVE", ["NONE"], [], [], 68000)


# ---- step 5: hold capacity per Dhaka hour -------------------------------------------


def test_hold_capacity_per_dhaka_clock_hour():
    next_hour = lambda sid, seq: {**transfer(sid, seq, amount=6000),
                                  "ts": "2026-12-11T00:05:00+06:00", "received_at": "2026-12-11T00:05:00+06:00"}
    first, second, third = night([pay(6000, minute=2), pay(6000, minute=59), next_hour], ruleset(HOLD_5000), capacity=1)
    assert summary(first) == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-1"], [], 74000)
    assert summary(second) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-1"], [], 68000)
    assert summary(third) == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-1"], [], 62000)


def test_capacity_does_not_come_back_when_a_hold_is_resolved():
    bodies = night([pay(6000), judge(2, "FRAUD"), pay(6000, minute=3)], ruleset(HOLD_5000), capacity=1)
    assert bodies[2]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]


def test_zero_capacity_turns_every_hold_into_approve():
    (body,) = night([pay(6000)], ruleset(HOLD_5000), capacity=0)
    assert summary(body) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-1"], [], 74000)


# ---- step 7: INTERNAL credits ----------------------------------------------------


def test_internal_approve_credits_the_receiver_now():
    sent, received = night([internal(1000), credit(1)], ruleset(HOLD_5000))
    assert summary(sent) == ("APPROVE", ["NONE"], [], [], 79000)
    assert received["balance_after"] == 1000 + 1000 + 1


def test_internal_hold_credits_the_receiver_only_on_legit():
    held, before, ack, after, sender = night(
        [internal(6000), credit(1), judge(2, "LEGIT"), credit(1), pay(100, minute=3)], ruleset(HOLD_5000))
    assert summary(held) == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-1"], [], 74000)
    assert before["balance_after"] == 1001 and ack == ACK
    assert after["balance_after"] == 1001 + 6000 + 1
    assert sender["balance_after"] == 74000 - 100  # captured: no change for the sender


# ---- analyst verdicts (§10.4) --------------------------------------------------------


def test_fraud_verdict_releases_the_hold_once():
    bodies = night([pay(6000), judge(2, "FRAUD"), judge(2, "FRAUD"), judge(2, "LEGIT"), pay(100)], ruleset(HOLD_5000))
    assert bodies[0]["balance_after"] == 74000
    assert bodies[1] == bodies[2] == bodies[3] == ACK
    assert bodies[4]["balance_after"] == 80000 - 100


def test_verdict_on_an_approved_event_moves_no_money():
    bodies = night([pay(1000), judge(2, "FRAUD"), pay(100)], ruleset(HOLD_5000))
    assert bodies[2]["balance_after"] == 79000 - 100


def test_verdict_on_a_future_or_non_money_seq_moves_no_money():
    bodies = night([judge(3, "FRAUD"), pay(6000), login, judge(4, "FRAUD"), pay(100)], ruleset(HOLD_5000))
    assert bodies[1]["decision"] == "HOLD" and bodies[1]["balance_after"] == 74000
    assert bodies[4]["balance_after"] == 74000 - 100  # the hold stayed open


def test_fraud_verdict_on_a_transfer_confirms_its_payee():
    bodies = night([to_payee("X-9"), to_payee("X-9"), judge(2, "FRAUD"), to_payee("X-9"), to_payee("X-1")],
                   ruleset(CONFIRMED))
    approved, before, ack, declined, other = bodies
    assert approved["decision"] == "APPROVE"
    assert before["decision"] == "APPROVE" and before["facts"] == {"counterparty.confirmed_fraud": False}
    assert ack == ACK
    assert summary(declined) == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"], [], 78000)
    assert declined["facts"] == {"counterparty.confirmed_fraud": True}
    assert other["facts"] == {"counterparty.confirmed_fraud": False}


def test_fraud_verdict_confirms_payee_even_when_the_transfer_was_declined():
    def broke(sid, seq):  # A-2 has 1000: declined at step 3
        event = {**transfer(sid, seq, amount=5000), "account_id": "A-2"}
        event["counterparty"]["account_id"] = "X-7"
        return event
    declined, ack, next_transfer = night([broke, judge(2, "FRAUD"), to_payee("X-7")], ruleset(CONFIRMED))
    assert declined["reason_codes"] == ["INSUFFICIENT_FUNDS"] and ack == ACK
    assert summary(next_transfer) == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"], [], 80000)
    assert next_transfer["facts"] == {"counterparty.confirmed_fraud": True}


def test_facts_echo_skips_event_fields_and_reaches_rules_only():
    (body,) = night([pay(1000)], ruleset(MULE_X666, CONFIRMED))
    assert body["facts"] == {"counterparty.confirmed_fraud": False}  # event.* never echoed


def test_disabled_rule_is_skipped_and_its_facts_not_echoed():
    rules = ruleset(HOLD_5000, CONFIRMED)
    rules["rules"][1]["enabled"] = False
    (body,) = night([pay(6000)], rules)
    assert summary(body)[:3] == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-1"])
    assert body["facts"] == {}


def test_facts_include_rules_after_a_stop():
    (body,) = night([to_payee("X-666")], ruleset(MULE_X666, CONFIRMED))
    assert body["matched_rules"] == ["R-1"]  # R-1 stopped evaluation
    assert body["facts"] == {"counterparty.confirmed_fraud": False}  # R-2's fact still echoed
