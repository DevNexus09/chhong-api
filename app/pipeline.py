"""Processing of one in-order event (SPEC PS §8.2, §10.1–§10.5; RL §1.8).

Money events run the §10.2 pipeline, steps 1–7. Every other event gets the plain ACK;
RULES_UPDATE / SESSION_START install their ruleset, ANALYST_VERDICT resolves a hold.
"""

import json
import time

from app import engine, features
from app.compiled_stub import NEVER, compile_ruleset_async, get_compiled  # → app.compiler when it lands
from app.events import MONEY, MONEY_IN, ack, parse_ts
from app.night import Hold, Night, Past

COMPILE_BUDGET_S = 6.0  # a money event waits for its rules at most this long after it arrived
DEFAULT = {"decision": "APPROVE", "reason": "NONE"}
DECISIONS = ("APPROVE", "HOLD", "DECLINE")


# ---- rulesets (RL §1.1, §1.8) ------------------------------------------------


def ruleset_of(event: dict) -> dict | None:
    if event["type"] == "SESSION_START":
        return event["config"]["rules"]
    if event["type"] == "RULES_UPDATE":
        return event["rules"]
    return None


def clean_ruleset(raw: dict) -> dict:
    """Rulesets are never validated (D8); keep only well-formed parts so nothing crashes."""
    default = raw.get("default") if type(raw.get("default")) is dict else {}
    rules = raw.get("rules") if type(raw.get("rules")) is list else []
    return {
        "version": str(raw.get("version", "")),
        "default": {
            "decision": default.get("decision") if default.get("decision") in DECISIONS else "APPROVE",
            "reason": default.get("reason") if type(default.get("reason")) is str else "NONE",
        },
        "rules": [r for r in rules if type(r) is dict and type(r.get("id")) is str
                  and type(r.get("priority")) is int and type(r.get("enabled")) is bool
                  and type(r.get("text")) is str],
    }


def on_arrival(night: Night, event: dict) -> None:
    """Called once per valid delivery, before sequencing: note the arrival time and
    start compiling a ruleset at once, so its ACK never waits for compilation."""
    seq = event["seq"]
    night.arrived.setdefault(seq, time.monotonic())
    rules = ruleset_of(event)
    if rules is not None and seq not in night.compiling and seq not in night.sequencer.done:
        night.compiling[seq] = compile_ruleset_async(clean_ruleset(rules))


def install_ruleset(night: Night, event: dict) -> None:
    """The ruleset is live for every later seq (RL §1)."""
    started = night.compiling.pop(event["seq"], None)
    night.ruleset = started or compile_ruleset_async(clean_ruleset(ruleset_of(event)))


def usable(compiled: object) -> bool:
    then = compiled.get("then") if type(compiled) is dict else None
    return type(then) is dict and then.get("decision") in DECISIONS and type(then.get("reason")) is str


async def ready_rules(night: Night, seq: int) -> list[dict]:
    """The live ruleset's ENABLED rules, compiled. One not ready in time is NEVER for
    this event only; later events await it again."""
    if night.ruleset is None:
        return []
    deadline = night.arrived.get(seq, time.monotonic()) + COMPILE_BUDGET_S
    ready = []
    for rule in night.ruleset.rules:
        if rule["enabled"] is not True:
            continue
        compiled = await get_compiled(rule, deadline - time.monotonic())
        ready.append({"id": rule["id"], "priority": rule["priority"], **(compiled if usable(compiled) else NEVER)})
    return ready


# ---- the event dispatcher ----------------------------------------------------


async def process(night: Night, event: dict) -> dict:
    """Runs under the night lock, in seq order. Returns the response body."""
    kind = event["type"]
    if kind in MONEY:
        body = await money_event(night, event)
    else:
        if ruleset_of(event) is not None:
            install_ruleset(night, event)
        elif kind == "ANALYST_VERDICT":
            apply_verdict(night, event)
        body = ack()
    remember(night, event)
    return body


def remember(night: Night, event: dict) -> None:
    night.arrived.pop(event["seq"], None)
    night.events_by_seq[event["seq"]] = event
    night.history.append(Past(event["seq"], event, parse_ts(event["ts"])))


# ---- money events: §10.2 steps 1–7 ------------------------------------------


async def money_event(night: Night, event: dict) -> dict:
    account, amount = event["account_id"], event["amount"]
    if event["type"] in MONEY_IN:  # step 1
        night.balances[account] += amount
        return response(night, event, "APPROVE", ["NONE"], explanation="APPROVE: money in, credited.")
    if account in night.frozen:  # step 2
        return response(night, event, "DECLINE", ["ACCOUNT_FROZEN"], explanation="DECLINE: ACCOUNT_FROZEN.")
    if night.balances[account] < amount:  # step 3
        return response(night, event, "DECLINE", ["INSUFFICIENT_FUNDS"],
                        explanation="DECLINE: INSUFFICIENT_FUNDS.")
    return await rule_engine_steps(night, event)


async def rule_engine_steps(night: Night, event: dict) -> dict:
    rules = await ready_rules(night, event["seq"])  # step 4
    names = list(dict.fromkeys(name for rule in rules for name in engine.fact_names(rule["when"])))
    facts = features.fact_values(night, event, names)  # before any money moves
    default = night.ruleset.default if night.ruleset else DEFAULT
    outcome = engine.evaluate(rules, default, facts)
    decision, reasons = outcome.decision, outcome.reason_codes
    explanation = explain(outcome, facts)
    hour = hour_of(event)
    if decision == "HOLD" and night.holds_per_hour.get(hour, 0) >= night.hold_capacity_per_hour:  # step 5
        decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        explanation = f"APPROVE: HOLD_CAPACITY_EXCEEDED, this hour's analyst capacity is used up. {explanation}"
    actions = []
    if decision == "DECLINE" and outcome.freeze:  # step 6
        actions = [{"type": "FREEZE", "account_id": event["account_id"]}]
        night.frozen.add(event["account_id"])
    apply_money(night, event, decision, hour)  # step 7
    echoed = {name: value for name, value in facts.items() if not name.startswith("event.")}
    return response(night, event, decision, reasons, outcome.matched_rules, actions, echoed, explanation)


def hour_of(event: dict) -> tuple:
    """The Dhaka-clock hour the event happened in (PS §10.3)."""
    ts = parse_ts(event["ts"])
    return ts.date(), ts.hour


def internal_receiver(event: dict) -> str | None:
    if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL":
        return event["counterparty"]["account_id"]
    return None


def apply_money(night: Night, event: dict, decision: str, hour: tuple) -> None:
    """APPROVE debits (and credits an INTERNAL payee now); HOLD reserves; DECLINE nothing."""
    account, amount, receiver = event["account_id"], event["amount"], internal_receiver(event)
    if decision == "APPROVE":
        night.balances[account] -= amount
        if receiver:
            night.balances[receiver] += amount
    elif decision == "HOLD":
        night.balances[account] -= amount
        night.holds[event["seq"]] = Hold(account, amount, receiver)
        night.holds_per_hour[hour] = night.holds_per_hour.get(hour, 0) + 1


def response(night: Night, event: dict, decision: str, reasons: list[str], matched: list[str] | None = None,
             actions: list[dict] | None = None, facts: dict | None = None, explanation: str = "") -> dict:
    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched or [],
        "actions": actions or [],
        "balance_after": night.balances[event["account_id"]],
        "facts": facts or {},
        "explanation": explanation,
    }


def explain(outcome: engine.Outcome, facts: dict) -> str:
    by = ", ".join(outcome.matched_rules) or "the default"
    shown = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in facts.items() if not k.startswith("event."))
    return f"{outcome.decision} by {by} ({', '.join(outcome.reason_codes)}); facts: {shown or 'none'}."


# ---- analyst verdicts (§10.4) ----------------------------------------------


def apply_verdict(night: Night, event: dict) -> None:
    ref, verdict = event["ref_seq"], event["verdict"]
    hold = night.holds.pop(ref, None)  # only a stored HOLD that is still open
    if hold and verdict == "FRAUD":
        night.balances[hold.account_id] += hold.amount  # released
    elif hold and verdict == "LEGIT" and hold.receiver:
        night.balances[hold.receiver] += hold.amount  # captured; the INTERNAL payee is credited now
    target = night.events_by_seq.get(ref)  # only processed events
    if verdict == "FRAUD" and target and target["type"] == "TRANSFER":
        night.confirmed_fraud.add(target["counterparty"]["account_id"])
