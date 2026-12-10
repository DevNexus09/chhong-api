"""Every fact a rule can read (SPEC Rule Language §1.5, §1.6, §2). None means missing.

- event.<path>: a field of the current event.
- Built-in facts: BUILT_INS, one small function each.
- Features f.*: FEATURES, a registry of declarations copied row by row from the §2
  keyword table. Each says which event types count, the shared key, the window in
  minutes, whether the current event also counts, and an optional filter.
"""

import json
from dataclasses import dataclass
from datetime import datetime

from app.engine import json_equal, leaf
from app.events import parse_date, parse_ts
from app.night import Night


def event_field(event: dict, path: str) -> object:
    """A dotted path of an event; absent or null → None (RL §1.5)."""
    value: object = event
    for key in path.split("."):
        if type(value) is not dict:
            return None
        value = value.get(key)
    return value


def whole_minutes(since: datetime, now: datetime) -> int:
    return int((now - since).total_seconds()) // 60  # rounded down (RL §1.6.4)


# ---- built-in facts (RL §1.5) ------------------------------------------------

MONEY_OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def account_balance(night: Night, event: dict, now: datetime) -> int | None:
    """Available balance just before this event (facts are computed before step 7)."""
    return night.balances.get(event["account_id"]) if event["type"] in MONEY_OUT else None


def txn_hour(night: Night, event: dict, now: datetime) -> int | None:
    return now.hour if event["type"] in MONEY_OUT else None


def txn_geo_is_home(night: Night, event: dict, now: datetime) -> bool | None:
    if event["type"] not in MONEY_OUT or "geo" not in event:  # only TRANSFER, MFS_CASHOUT carry geo
        return None
    return event["geo"] == event["customer"]["home_geo"]


def txn_amount_pct_of_monthly_avg(night: Night, event: dict, now: datetime) -> int | None:
    if event["type"] not in MONEY_OUT:
        return None
    return event["amount"] * 100 // max(1, event["customer"]["avg_monthly_out"])


def counterparty_is_new(night: Night, event: dict, now: datetime) -> bool | None:
    return event["counterparty"]["first_seen"] is None if event["type"] == "TRANSFER" else None


def counterparty_first_seen_days(night: Night, event: dict, now: datetime) -> int | None:
    if event["type"] != "TRANSFER" or event["counterparty"]["first_seen"] is None:
        return None
    return (now.date() - parse_date(event["counterparty"]["first_seen"])).days  # Dhaka calendar


def counterparty_confirmed_fraud(night: Night, event: dict, now: datetime) -> bool | None:
    if event["type"] != "TRANSFER":
        return None
    return event["counterparty"]["account_id"] in night.confirmed_fraud


def counterparty_mins_since_beneficiary_add(night: Night, event: dict, now: datetime) -> int | None:
    """Minutes since this customer last added this payee as a beneficiary; missing if never."""
    if event["type"] != "TRANSFER":
        return None
    customer, payee = event["customer"]["id"], event["counterparty"]["account_id"]
    for past in reversed(night.history):
        e = past.event
        if (e["type"] == "BENEFICIARY_ADD" and json_equal(event_field(e, "customer.id"), customer)
                and json_equal(event_field(e, "beneficiary.account_id"), payee)):
            return whole_minutes(past.ts, now)
    return None


BUILT_INS = {
    "account.balance": account_balance,
    "txn.hour": txn_hour,
    "txn.geo_is_home": txn_geo_is_home,
    "txn.amount_pct_of_monthly_avg": txn_amount_pct_of_monthly_avg,
    "counterparty.is_new": counterparty_is_new,
    "counterparty.first_seen_days": counterparty_first_seen_days,
    "counterparty.confirmed_fraud": counterparty_confirmed_fraud,
    "counterparty.mins_since_beneficiary_add": counterparty_mins_since_beneficiary_add,
}


# ---- feature kinds (RL §1.6) -------------------------------------------------


@dataclass(frozen=True)
class Where:
    """A filter on a past event, e.g. Where("success", "eq", False). Uses the rule operators."""

    field: str
    op: str
    value: object = None

    def passes(self, event: dict) -> bool:
        return leaf(event_field(event, self.field), self.op, self.value)


@dataclass(frozen=True, kw_only=True)
class Feature:
    types: tuple[str, ...]  # which event types count
    key: str  # shared with the current event: account_id, customer.id, card_id, ...
    window: int | None = None  # minutes before this event, both ends included; None = whole night
    current: bool = False  # does the current event also count (if it qualifies)?
    where: Where | None = None
    field: str | None = None  # the field Distinct / Latest read

    def qualifies(self, event: dict) -> bool:
        return event["type"] in self.types and (self.where is None or self.where.passes(event))

    def value(self, chosen: list[tuple[dict, datetime]], now: datetime) -> object:
        raise NotImplementedError


class Count(Feature):
    def value(self, chosen, now):
        return len(chosen)  # 0 if none


class Distinct(Feature):
    def value(self, chosen, now):
        """Different values of `field`; values of different JSON types differ."""
        values = {canonical(event_field(e, self.field)) for e, _ in chosen if event_field(e, self.field) is not None}
        return len(values)


class Sum(Feature):
    def value(self, chosen, now):
        return sum(e["amount"] for e, _ in chosen if type(e.get("amount")) is int)  # 0 if none


class Max(Feature):
    def value(self, chosen, now):
        amounts = [e["amount"] for e, _ in chosen if type(e.get("amount")) is int]
        return max(amounts) if amounts else None  # missing if none


class Latest(Feature):
    def value(self, chosen, now):
        return event_field(chosen[-1][0], self.field) if chosen else None  # missing if none / no field


class MinsSince(Feature):
    def value(self, chosen, now):
        return whole_minutes(chosen[-1][1], now) if chosen else None  # missing if none


def canonical(value: object) -> str:
    """Hashable and type-aware: "1", 1 and true are three different values."""
    return json.dumps([type(value).__name__, value], sort_keys=True)


# ---- the registry: one entry per keyword of the §2 table ------------------------

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
CARD = ("CARD_TXN",)
CASHOUT = ("MFS_CASHOUT",)
LOGIN = ("LOGIN",)
TRANSFER = ("TRANSFER",)
FAILED = Where("success", "eq", False)
SUCCEEDED = Where("success", "eq", True)
PAYEE = "counterparty.account_id"

FEATURES: dict[str, Feature] = {
    "f.agents_90m": Distinct(field="agent_id", types=CASHOUT, key="account_id", window=90, current=True),
    "f.bills_20m": Count(types=("BILL_PAY",), key="account_id", window=20),
    "f.card_30m": Count(types=CARD, key="card_id", window=30),
    "f.card_cnt_5m": Count(types=CARD, key="card_id", window=5),
    "f.card_count_10m": Count(types=CARD, key="card_id", window=10),
    "f.card_max_120m": Max(types=CARD, key="card_id", window=120, current=True),
    "f.card_max_30m": Max(types=CARD, key="card_id", window=30),
    "f.card_txn_15m": Count(types=CARD, key="card_id", window=15),
    "f.cash_count_60m": Count(types=CASHOUT, key="customer.id", window=60),
    "f.cash_max_45m": Max(types=CASHOUT, key="account_id", window=45),
    "f.cashouts_10m": Count(types=CASHOUT, key="account_id", window=10),
    "f.cp_senders_30m": Distinct(field="account_id", types=TRANSFER, key=PAYEE, window=30, current=True),
    "f.cust_amt_60m": Sum(types=("TRANSFER", "LOGIN"), key="customer.id", window=60),
    "f.dev_big_60m": Count(types=("TRANSFER", "MFS_CASHOUT"), key="device_id", window=60,
                           where=Where("amount", "gte", 10000)),
    "f.dev_fail_30m": Count(types=LOGIN, key="device_id", window=30, where=FAILED),
    "f.dev_people_60m": Distinct(field="customer.id", types=("LOGIN", "TRANSFER"), key="device_id", window=60),
    "f.devices_60m": Distinct(field="device_id", types=LOGIN, key="customer.id", window=60),
    "f.failed_25m": Count(types=LOGIN, key="customer.id", window=25, where=FAILED),
    **{f"f.failed_logins_{n}m": Count(types=LOGIN, key="customer.id", window=n, where=FAILED)
       for n in (20, 30, 45, 60)},
    "f.last_memo": Latest(field="memo", types=TRANSFER, key="account_id"),
    "f.last_out_memo": Latest(field="memo", types=("TRANSFER", "MFS_CASHOUT"), key="account_id"),
    "f.last_reset_method": Latest(field="method", types=("PASSWORD_RESET",), key="customer.id"),
    "f.mins_since_device_change": MinsSince(types=("DEVICE_CHANGE",), key="customer.id"),
    "f.mins_since_fail": MinsSince(types=LOGIN, key="customer.id", where=FAILED),
    "f.mins_since_login": MinsSince(types=LOGIN, key="customer.id", where=SUCCEEDED),
    "f.mins_since_out": MinsSince(types=OUT, key="account_id"),
    "f.mins_since_reset": MinsSince(types=("PASSWORD_RESET",), key="customer.id"),
    "f.mins_since_sim_swap": MinsSince(types=("SIM_SWAP",), key="customer.id"),
    "f.new_device": Latest(field="new_device_id", types=("DEVICE_CHANGE",), key="customer.id"),
    "f.out_cnt_60m": Count(types=OUT, key="account_id", window=60),
    **{f"f.out_count_{n}m": Count(types=OUT, key="account_id", window=n) for n in (10, 15, 20, 25, 30)},
    "f.out_new_sum_90m": Sum(types=TRANSFER, key="account_id", window=90,
                             where=Where("counterparty.first_seen", "is_missing")),
    "f.out_sum_30m_inc": Sum(types=OUT, key="account_id", window=30, current=True),
    **{f"f.out_sum_{n}m": Sum(types=OUT, key="account_id", window=n) for n in (15, 30, 60, 90)},
    "f.payers_60m": Distinct(field="account_id", types=TRANSFER, key=PAYEE, window=60),
    "f.senders_15m": Distinct(field="account_id", types=TRANSFER, key=PAYEE, window=15, current=True),
    "f.senders_to_cp_60m": Distinct(field="account_id", types=TRANSFER, key=PAYEE, window=60, current=True),
    "f.small_card_10m": Count(types=CARD, key="card_id", window=10, where=Where("amount", "lte", 100)),
    "f.tr_max_60m": Max(types=TRANSFER, key="account_id", window=60),
}


def compute_feature(feature: Feature, night: Night, event: dict, now: datetime) -> object:
    """§1.6: history events of the right type and filter, with the same key value,
    inside [now − window, now]; plus the current event where the table says so."""
    key_value = event_field(event, feature.key)
    if key_value is None:
        return None  # the current event has no value at the key → missing
    chosen = []
    for past in night.history:  # seq order
        in_window = feature.window is None or 0 <= (now - past.ts).total_seconds() <= feature.window * 60
        if in_window and feature.qualifies(past.event) and json_equal(event_field(past.event, feature.key), key_value):
            chosen.append((past.event, past.ts))
    if feature.current and feature.qualifies(event):
        chosen.append((event, now))
    return feature.value(chosen, now)


# ---- entry point -------------------------------------------------------------


def fact_value(night: Night, event: dict, name: str, now: datetime) -> object:
    if name.startswith("event."):
        return event_field(event, name[len("event."):])
    if name in BUILT_INS:
        return BUILT_INS[name](night, event, now)
    if name in FEATURES:
        return compute_feature(FEATURES[name], night, event, now)
    return None  # not in the keyword table → missing (RL §1.6.5; echoed as null, D6)


def fact_values(night: Night, event: dict, names: list[str]) -> dict:
    """Every named fact for the current event, computed before its money effect."""
    now = parse_ts(event["ts"])
    return {name: fact_value(night, event, name, now) for name in names}
