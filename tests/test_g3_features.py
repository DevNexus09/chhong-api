"""G3 features and built-ins, unit-tested on synthetic nights (RL §1.5, §1.6, §2).

The parametrized tests run every one of the 49 features through the same checks:
empty value, window edges, key, current-counts flag, type, filter, missing key.
"""

from datetime import datetime, timedelta

import pytest

from app.events import DHAKA
from app.features import FEATURES, Count, Distinct, Latest, Max, MinsSince, Sum, fact_value, fact_values
from app.night import Night, Past

NOW = datetime(2026, 12, 10, 23, 30, tzinfo=DHAKA)
ALL_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN", "SIM_SWAP", "DEVICE_CHANGE",
             "PASSWORD_RESET", "BENEFICIARY_ADD", "SALARY_CREDIT", "REMITTANCE_IN")
_counter = iter(range(1, 10**6))


def make(type_: str, key: str | None = None, key_value: str = "K-1", amount: int = 700, **fields) -> dict:
    """An event carrying every field any feature reads; `key` is set to key_value."""
    n = next(_counter)
    event = {
        "type": type_, "seq": n, "customer": {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 30000},
        "account_id": "A-1", "card_id": "CARD-1", "device_id": "D-1", "amount": amount,
        "counterparty": {"account_id": "X-1", "first_seen": None}, "success": False,
        "agent_id": f"G-{n}", "memo": f"memo-{n}", "method": f"M-{n}", "new_device_id": f"D-new-{n}",
    }
    if key:
        set_path(event, key, key_value)
    event.update(fields)
    return event


def set_path(event: dict, path: str, value) -> None:
    *parents, last = path.split(".")
    for p in parents:
        event = event[p]
    if value is None:
        event.pop(last, None)
    else:
        event[last] = value


def qualifying(name: str, **fields) -> dict:
    """An event of the feature's first type that passes its filter (on the filter's edge)."""
    f = FEATURES[name]
    event = make(f.types[0], f.key, **fields)
    if f.where:
        set_path(event, f.where.field, f.where.value)  # eq False/True, gte/lte edge, is_missing → removed
    return event


def night_with(*items: tuple[dict, datetime]) -> Night:
    night = Night("S-test", 5, 1500, {"A-1": 50000})
    night.history = [Past(e["seq"], e, ts) for e, ts in items]
    return night


def contribution(name: str, events: list[tuple[dict, datetime]]):
    """What the feature should be, given exactly these counted events (oldest first)."""
    f = FEATURES[name]
    if isinstance(f, Distinct):
        return len({(type(v), v) for e, _ in events if (v := field_of(e, f.field)) is not None})
    if isinstance(f, Count):
        return len(events)
    if isinstance(f, Sum):
        return sum(e["amount"] for e, _ in events)
    if isinstance(f, Max):
        return max((e["amount"] for e, _ in events), default=None)
    if isinstance(f, Latest):
        return events[-1][0].get(f.field) if events else None
    return int((NOW - events[-1][1]).total_seconds()) // 60 if events else None  # MinsSince


def field_of(event: dict, path: str):
    for key in path.split("."):
        event = event.get(key) if type(event) is dict else None
    return event


def value(name: str, night: Night, current: dict):
    return fact_value(night, current, name, NOW)


def window_of(name: str) -> int:
    return FEATURES[name].window or 600  # no window: anything earlier tonight counts


NAMES = sorted(FEATURES)


def test_registry_has_all_49_keywords():
    assert len(FEATURES) == 49


@pytest.mark.parametrize("name", NAMES)
def test_empty_history(name):
    current = qualifying(name, amount=900)
    counted = [(current, NOW)] if FEATURES[name].current else []
    assert value(name, night_with(), current) == contribution(name, counted)


@pytest.mark.parametrize("name", NAMES)
def test_window_start_is_included(name):
    past = (qualifying(name), NOW - timedelta(minutes=window_of(name)))
    current = qualifying(name, amount=900)
    counted = [past] + ([(current, NOW)] if FEATURES[name].current else [])
    assert value(name, night_with(past), current) == contribution(name, counted)


@pytest.mark.parametrize("name", [n for n in NAMES if FEATURES[n].window])
def test_one_second_outside_the_window_is_excluded(name):
    past = (qualifying(name), NOW - timedelta(minutes=FEATURES[name].window, seconds=1))
    current = qualifying(name, amount=900)
    counted = [(current, NOW)] if FEATURES[name].current else []
    assert value(name, night_with(past), current) == contribution(name, counted)


@pytest.mark.parametrize("name", NAMES)
def test_other_key_value_never_counts(name):
    past = (qualifying(name, key_value="K-other"), NOW - timedelta(minutes=1))
    current = qualifying(name, amount=900)
    counted = [(current, NOW)] if FEATURES[name].current else []
    assert value(name, night_with(past), current) == contribution(name, counted)


@pytest.mark.parametrize("name", NAMES)
def test_past_event_without_the_key_never_counts(name):
    past = qualifying(name)
    set_path(past, FEATURES[name].key, None)
    current = qualifying(name, amount=900)
    counted = [(current, NOW)] if FEATURES[name].current else []
    assert value(name, night_with((past, NOW - timedelta(minutes=1))), current) == contribution(name, counted)


@pytest.mark.parametrize("name", NAMES)
def test_current_event_without_the_key_is_missing_not_zero(name):
    past = (qualifying(name), NOW - timedelta(minutes=1))
    current = qualifying(name)
    set_path(current, FEATURES[name].key, None)
    assert value(name, night_with(past), current) is None


@pytest.mark.parametrize("name", NAMES)
def test_other_event_types_never_count(name):
    other = next(t for t in ALL_TYPES if t not in FEATURES[name].types)
    past = (make(other, FEATURES[name].key), NOW - timedelta(minutes=1))
    current = qualifying(name, amount=900)
    counted = [(current, NOW)] if FEATURES[name].current else []
    assert value(name, night_with(past), current) == contribution(name, counted)


@pytest.mark.parametrize("name", [n for n in NAMES if FEATURES[n].where])
def test_past_event_failing_the_filter_never_counts(name):
    where = FEATURES[name].where
    past = qualifying(name)
    failing = {("success", False): True, ("success", True): False,
               ("amount", 10000): 9999, ("amount", 100): 101,
               ("counterparty.first_seen", None): "2025-01-01"}[(where.field, where.value)]
    set_path(past, where.field, failing)
    current = qualifying(name, amount=900)
    counted = [(current, NOW)] if FEATURES[name].current else []
    assert value(name, night_with((past, NOW - timedelta(minutes=1))), current) == contribution(name, counted)


@pytest.mark.parametrize("name", [n for n in NAMES if FEATURES[n].current])
def test_current_counts_only_if_it_qualifies(name):
    current = make("SIM_SWAP", FEATURES[name].key)  # wrong type: does not qualify
    assert value(name, night_with(), current) == contribution(name, [])


# ---- hand-picked semantics -----------------------------------------------------


def test_distinct_counts_values_once_and_types_apart():
    def cashout(agent):
        return (make("MFS_CASHOUT", agent_id=agent), NOW - timedelta(minutes=5))
    night = night_with(cashout("G-1"), cashout("G-1"), cashout(1), cashout("1"))
    assert value("f.agents_90m", night, make("BILL_PAY")) == 3  # "G-1", 1, "1"


def test_cp_senders_counts_the_current_sender_once():
    night = night_with((make("TRANSFER", account_id="A-1"), NOW - timedelta(minutes=5)),
                       (make("TRANSFER", account_id="A-2"), NOW - timedelta(minutes=4)))
    assert value("f.cp_senders_30m", night, make("TRANSFER", account_id="A-1")) == 2
    assert value("f.senders_to_cp_60m", night, make("TRANSFER", account_id="A-3")) == 3
    assert value("f.payers_60m", night, make("TRANSFER", account_id="A-3")) == 2


def test_cust_amt_skips_logins_without_amount():
    login = make("LOGIN")
    del login["amount"]
    night = night_with((login, NOW - timedelta(minutes=5)), (make("TRANSFER", amount=400), NOW - timedelta(minutes=4)))
    assert value("f.cust_amt_60m", night, make("TRANSFER")) == 400


def test_latest_takes_the_newest_even_without_the_field():
    older = make("TRANSFER", memo="first")
    newer = make("TRANSFER")
    del newer["memo"]
    night = night_with((older, NOW - timedelta(minutes=9)), (newer, NOW - timedelta(minutes=2)))
    assert value("f.last_memo", night, make("TRANSFER")) is None


def test_mins_since_rounds_down():
    night = night_with((make("SIM_SWAP"), NOW - timedelta(minutes=15, seconds=59)))
    assert value("f.mins_since_sim_swap", night, make("TRANSFER")) == 15


def test_dev_big_on_a_cashout_is_missing_it_has_no_device():
    current = make("MFS_CASHOUT")
    del current["device_id"]
    night = night_with((make("TRANSFER", amount=20000), NOW - timedelta(minutes=5)))
    assert value("f.dev_big_60m", night, current) is None


def test_unknown_names_are_missing():
    assert value("f.out_count_45m", night_with(), make("TRANSFER")) is None
    assert value("unknown.risk_score", night_with(), make("TRANSFER")) is None


# ---- built-in facts (RL §1.5) --------------------------------------------------


def transfer(**overrides) -> dict:
    event = {
        "type": "TRANSFER", "seq": 9, "ts": "2026-12-10T23:30:00+06:00", "account_id": "A-1", "amount": 15000,
        "geo": "Dhaka", "customer": {"id": "C-1", "home_geo": "Rajshahi", "avg_monthly_out": 30000},
        "counterparty": {"account_id": "X-1", "first_seen": None},
    }
    return {**event, **overrides}


def test_money_out_built_ins():
    facts = fact_values(night_with(), transfer(), ["account.balance", "txn.hour", "txn.geo_is_home",
                                                   "txn.amount_pct_of_monthly_avg"])
    assert facts == {"account.balance": 50000, "txn.hour": 23, "txn.geo_is_home": False,
                     "txn.amount_pct_of_monthly_avg": 50}


def test_amount_pct_floors_and_guards_a_zero_average():
    zero = transfer(customer={"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 0}, amount=7)
    assert fact_values(night_with(), zero, ["txn.amount_pct_of_monthly_avg"]) == {"txn.amount_pct_of_monthly_avg": 700}
    odd = transfer(amount=1)
    assert fact_values(night_with(), odd, ["txn.amount_pct_of_monthly_avg"]) == {"txn.amount_pct_of_monthly_avg": 0}


def test_geo_is_home_missing_on_events_without_geo():
    card = {**transfer(type="CARD_TXN")}
    del card["geo"]
    assert fact_values(night_with(), card, ["txn.geo_is_home"]) == {"txn.geo_is_home": None}
    home = transfer(geo="Rajshahi")
    assert fact_values(night_with(), home, ["txn.geo_is_home"]) == {"txn.geo_is_home": True}


def test_txn_hour_is_the_dhaka_clock_hour():
    early = transfer(ts="2026-12-11T00:05:00+06:00")
    assert fact_values(night_with(), early, ["txn.hour"]) == {"txn.hour": 0}


def test_counterparty_built_ins_on_a_new_payee():
    names = ["counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
             "counterparty.mins_since_beneficiary_add"]
    assert fact_values(night_with(), transfer(), names) == {
        "counterparty.is_new": True, "counterparty.first_seen_days": None,
        "counterparty.confirmed_fraud": False, "counterparty.mins_since_beneficiary_add": None}


def test_first_seen_days_counts_dhaka_calendar_days():
    known = transfer(ts="2026-12-11T00:05:00+06:00", counterparty={"account_id": "X-1", "first_seen": "2026-12-10"})
    facts = fact_values(night_with(), known, ["counterparty.is_new", "counterparty.first_seen_days"])
    assert facts == {"counterparty.is_new": False, "counterparty.first_seen_days": 1}


def test_mins_since_beneficiary_add_matches_customer_and_payee():
    add = {"type": "BENEFICIARY_ADD", "seq": 1, "customer": {"id": "C-1"}, "beneficiary": {"account_id": "X-1"}}
    later = {**add, "seq": 2}
    other_payee = {**add, "seq": 3, "beneficiary": {"account_id": "X-2"}}
    other_customer = {**add, "seq": 4, "customer": {"id": "C-2"}}
    night = night_with((add, NOW - timedelta(minutes=50)), (later, NOW - timedelta(minutes=20, seconds=30)),
                       (other_payee, NOW - timedelta(minutes=5)), (other_customer, NOW - timedelta(minutes=4)))
    facts = fact_values(night, transfer(), ["counterparty.mins_since_beneficiary_add"])
    assert facts == {"counterparty.mins_since_beneficiary_add": 20}


def test_counterparty_facts_missing_on_other_types():
    names = ["counterparty.is_new", "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"]
    cashout = transfer(type="MFS_CASHOUT")
    assert set(fact_values(night_with(), cashout, names).values()) == {None}


def test_confirmed_fraud_reads_the_night():
    night = night_with()
    night.confirmed_fraud.add("X-1")
    assert fact_values(night, transfer(), ["counterparty.confirmed_fraud"]) == {"counterparty.confirmed_fraud": True}
