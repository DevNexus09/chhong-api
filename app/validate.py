"""Arrival validation (SPEC PS §7, §8.4): raw body → event dict, or ApiError(400, CODE).

Order: MALFORMED_JSON → envelope → UNKNOWN_TYPE → UNKNOWN_SESSION → timestamps →
fields of the type → UNKNOWN_ACCOUNT. Fields not in the spec are ignored.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass

from app.errors import ApiError
from app.events import MONEY, parse_date, parse_ts

# ---- value checks: each returns True when the value is valid ----------------


def is_str(v: object) -> bool:
    return type(v) is str


def is_int(v: object) -> bool:
    return type(v) is int  # never bool, never float


def is_positive(v: object) -> bool:
    return is_int(v) and v > 0


def is_non_negative(v: object) -> bool:
    return is_int(v) and v >= 0


def is_bool(v: object) -> bool:
    return type(v) is bool


def is_object(v: object) -> bool:
    return type(v) is dict


def is_timestamp(v: object) -> bool:
    return parse_ts(v) is not None


def is_date(v: object) -> bool:
    return parse_date(v) is not None


def one_of(*values: str) -> Callable[[object], bool]:
    return lambda v: type(v) is str and v in values


# ---- field modifiers ---------------------------------------------------------


@dataclass(frozen=True)
class MayBeAbsent:
    """May be absent or null (memo)."""

    check: object


@dataclass(frozen=True)
class Nullable:
    """Key required, value may be null (counterparty.first_seen)."""

    check: object


@dataclass(frozen=True)
class ListOf:
    """A JSON array whose every item passes `item`."""

    item: object
    non_empty: bool = False


# ---- schemas (PS §7.3–§7.7, RL §1.1) ------------------------------------------

CUSTOMER = {
    "id": is_str,
    "segment": one_of("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"),
    "age_band": one_of("18-25", "26-35", "36-45", "46-59", "60+"),
    "account_age_days": is_non_negative,
    "last_active_days": is_non_negative,
    "avg_monthly_out": is_non_negative,
    "home_geo": is_str,
}
COUNTERPARTY = {"account_id": is_str, "bank": is_str, "name": is_str, "first_seen": Nullable(is_date)}
BENEFICIARY = {"account_id": is_str, "bank": is_str, "name": is_str}
MERCHANT = {"id": is_str, "category": is_str, "country": is_str}

# Shallow on purpose (D8): a ruleset must be a JSON object; its contents are never
# validated, because "You never need to validate a ruleset" (RL §1.1).
RULESET = is_object
CONFIG = {
    "night_start": is_timestamp,
    "night_end": is_timestamp,
    "hold_capacity_per_hour": is_non_negative,
    "gap_timeout_ms": is_positive,
    "accounts": ListOf({"account_id": is_str, "customer_id": is_str, "balance": is_non_negative}, non_empty=True),
    "rules": RULESET,
}

TYPE_FIELDS: dict[str, dict] = {
    "ANALYST_VERDICT": {"ref_seq": is_positive, "verdict": one_of("FRAUD", "LEGIT")},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": BENEFICIARY},
    "BILL_PAY": {"customer": CUSTOMER, "account_id": is_str, "amount": is_positive, "biller_category": is_str},
    "CARD_TXN": {
        "customer": CUSTOMER, "account_id": is_str, "amount": is_positive, "card_id": is_str,
        "merchant": MERCHANT, "entry_mode": one_of("ONLINE", "POS"),
    },
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": is_str, "new_device_id": is_str},
    "LOGIN": {"customer": CUSTOMER, "device_id": is_str, "geo": is_str, "success": is_bool},
    "MFS_CASHOUT": {
        "customer": CUSTOMER, "account_id": is_str, "amount": is_positive, "agent_id": is_str,
        "geo": is_str, "memo": MayBeAbsent(is_str),
    },
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": is_str, "method": is_str},
    "REMITTANCE_IN": {"customer": CUSTOMER, "account_id": is_str, "amount": is_positive, "source_country": is_str},
    "RULES_UPDATE": {"rules": RULESET},
    "SALARY_CREDIT": {"customer": CUSTOMER, "account_id": is_str, "amount": is_positive, "source": is_str},
    "SESSION_END": {},
    "SESSION_START": {"config": CONFIG},
    "SIM_SWAP": {"customer": CUSTOMER},
    "TRANSFER": {
        "customer": CUSTOMER, "account_id": is_str, "amount": is_positive,
        "rail": one_of("NPSB", "BEFTN", "RTGS", "INTERNAL"), "device_id": is_str, "geo": is_str,
        "counterparty": COUNTERPARTY, "memo": MayBeAbsent(is_str),
    },
}

ENVELOPE = {"session_id": is_str, "seq": is_positive, "type": is_str, "ts": is_str, "received_at": is_str}
TIMESTAMPS = {"ts": is_timestamp, "received_at": is_timestamp}


# ---- the walker -------------------------------------------------------------


def bad(code: str) -> ApiError:
    return ApiError(400, code)


def check_fields(obj: dict, schema: dict) -> None:
    """Every field of `schema` in order: absent/null → MISSING_FIELD, wrong → INVALID_FIELD."""
    for name, spec in schema.items():
        value = obj.get(name)
        if isinstance(spec, MayBeAbsent):
            if value is None:
                continue
            spec = spec.check
        elif isinstance(spec, Nullable):
            if name not in obj:
                raise bad("MISSING_FIELD")
            if value is None:
                continue
            spec = spec.check
        elif value is None:
            raise bad("MISSING_FIELD")
        check_value(value, spec)


def check_value(value: object, spec: object) -> None:
    if isinstance(spec, dict):  # a nested block
        if type(value) is not dict:
            raise bad("INVALID_FIELD")
        check_fields(value, spec)
    elif isinstance(spec, ListOf):
        if type(value) is not list or (spec.non_empty and not value):
            raise bad("INVALID_FIELD")
        for item in value:
            check_value(item, spec.item)
    elif not spec(value):
        raise bad("INVALID_FIELD")


# ---- entry point -------------------------------------------------------------


def _reject_constant(name: str) -> None:
    raise ValueError(f"not JSON: {name}")  # NaN / Infinity are not valid JSON


def parse_body(raw: bytes) -> dict:
    try:
        body = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise bad("MALFORMED_JSON") from None
    if type(body) is not dict:
        raise bad("MALFORMED_JSON")
    return body


def check_accounts(event: dict, accounts: frozenset[str]) -> None:
    """UNKNOWN_ACCOUNT: a money event's account, or an INTERNAL transfer's payee (PS §8.4)."""
    if event["type"] not in MONEY:
        return
    if event["account_id"] not in accounts:
        raise bad("UNKNOWN_ACCOUNT")
    if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL" \
            and event["counterparty"]["account_id"] not in accounts:
        raise bad("UNKNOWN_ACCOUNT")


def validate(raw: bytes, accounts_of: Callable[[str], frozenset[str] | None]) -> dict:
    """The event dict, or ApiError(400, CODE). accounts_of(session_id) is None for an unknown night."""
    event = parse_body(raw)
    check_fields(event, ENVELOPE)
    if event["type"] not in TYPE_FIELDS:
        raise bad("UNKNOWN_TYPE")
    accounts = accounts_of(event["session_id"])
    if accounts is None and event["type"] != "SESSION_START":
        raise bad("UNKNOWN_SESSION")
    check_fields(event, TIMESTAMPS)
    check_fields(event, TYPE_FIELDS[event["type"]])
    if accounts is not None:
        check_accounts(event, accounts)
    return event
