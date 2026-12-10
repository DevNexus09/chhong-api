"""Processing of one in-order event (SPEC PS §8.2, §10.2).

G1: non-money events get the plain ACK; money events a placeholder APPROVE (G2 replaces it).
"""

from app.events import MONEY, ack, parse_ts
from app.night import Night, Past


async def process(night: Night, event: dict) -> dict:
    """Runs under the night lock, in seq order. Returns the response body."""
    body = money_placeholder(night, event) if event["type"] in MONEY else ack()
    night.history.append(Past(event["seq"], event, parse_ts(event["ts"])))
    return body


def money_placeholder(night: Night, event: dict) -> dict:
    return {
        "decision": "APPROVE",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
        "balance_after": night.balances[event["account_id"]],
        "facts": {},
        "explanation": "APPROVE: placeholder until the rule engine is built.",
    }
