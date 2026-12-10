"""Stand-in for app/compiler/ until session B lands it. Same interface:

    compile_ruleset_async(ruleset) -> CompiledRuleset   (starts compiling at once)
    async get_compiled(rule, timeout_s) -> compiled rule, or NEVER

Answers from a fixed dict of known texts (Night 0 + our scenario texts); every other
text compiles to NEVER, a rule that never matches.
"""

import asyncio
import copy
from dataclasses import dataclass

NEVER = {"when": {"any": []}, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}

ATO_02 = {
    "when": {"all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True},
        {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                 {"fact": "f.out_count_10m", "op": "gte", "value": 1}]},
    ]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}
ATO_03 = {
    "when": {"all": [
        {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    ]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": False,
}

KNOWN: dict[str, dict] = {
    # Night 0, seq 1 (R-1) and seq 5 (R-2): Rule Language §1.7.
    "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.": ATO_02,
    "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.": ATO_02,
    "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.": ATO_03,
    # Scenario texts used by our tests (written to Rule Language §1.7 conventions).
    "If the amount is at least 5000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.": {
        "when": {"fact": "event.amount", "op": "gte", "value": 5000},
        "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False},
        "stop": False,
    },
    "If the payee's account is one of these: \"X-666\", decline it as mule activity, freeze the account, and don't check any further rules.": {
        "when": {"fact": "event.counterparty.account_id", "op": "in", "value": ["X-666"]},
        "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True},
        "stop": True,
    },
    "If the memo contains any of these, ignoring case: \"lottery\", decline it as a social engineering scam, and keep checking the rest.": {
        "when": {"fact": "event.memo", "op": "contains_any", "value": ["lottery"]},
        "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False},
        "stop": False,
    },
    "If the bank's analysts have confirmed the payee as a fraudster, decline it as mule activity, and don't check any further rules.": {
        "when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
        "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": True,
    },
    "If this account has made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 15 minutes before this one, decline it as mule activity, and don't check any further rules.": {
        "when": {"fact": "f.out_count_15m", "op": "gte", "value": 2},
        "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": True,
    },
    "If the customer has failed to log in 2 or more times in the 30 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest.": {
        "when": {"fact": "f.failed_logins_30m", "op": "gte", "value": 2},
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": False,
    },
    "If the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the 30 minutes before this one, including this one, add up to more than 50000 Taka, decline it as mule activity, and don't check any further rules.": {
        "when": {"fact": "f.out_sum_30m_inc", "op": "gt", "value": 50000},
        "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": True,
    },
}


@dataclass
class CompiledRuleset:
    version: str
    default: dict  # {decision, reason}
    rules: list[dict]  # {id, priority, enabled, text, task}


async def _compile(text: str) -> dict:
    return copy.deepcopy(KNOWN.get(text, NEVER))


def compile_ruleset_async(ruleset: dict) -> CompiledRuleset:
    """Starts compiling every rule now (one task each); returns at once."""
    rules = [{**rule, "task": asyncio.ensure_future(_compile(rule["text"]))} for rule in ruleset["rules"]]
    return CompiledRuleset(ruleset["version"], ruleset["default"], rules)


async def get_compiled(rule: dict, timeout_s: float) -> dict:
    """The compiled form of one rule, or NEVER if it isn't ready in time or failed."""
    task = rule["task"]
    try:
        if task.done():
            return task.result()
        return await asyncio.wait_for(asyncio.shield(task), max(timeout_s, 0))
    except Exception:
        return NEVER
