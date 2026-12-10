"""Event-type sets, the plain ACK body and timestamp parsing (SPEC PS §7, §8.2, §10.1)."""

import re
from datetime import date, datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))  # Asia/Dhaka, UTC+06:00, no DST

MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT

TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def ack() -> dict:
    """The one correct response to every non-money event (PS §8.2). A fresh dict each time."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def parse_ts(value: object) -> datetime | None:
    """A strict timestamp as a Dhaka-time datetime, or None if it isn't one."""
    if type(value) is not str or not TIMESTAMP.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value).astimezone(DHAKA)
    except (ValueError, OverflowError):  # bad month/day, or year overflow on conversion
        return None


def parse_date(value: object) -> date | None:
    """A strict YYYY-MM-DD date, or None if it isn't one."""
    if type(value) is not str or not DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
