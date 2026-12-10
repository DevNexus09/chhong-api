"""G1 validation (PS §7, §8.4; D4): every 400 code, type traps, optional fields."""

import copy

import pytest

from tests.helpers import ACK, assert_error, login, session_start, transfer, unique


@pytest.fixture
def sid(client):
    sid = unique()
    response = client.post("/decide", json=session_start(sid))
    assert response.status_code == 200 and response.json() == ACK
    return sid


def post(client, event):
    return client.post("/decide", json=event)


def without(event: dict, path: str) -> dict:
    """A deep copy of event with the dotted path removed."""
    event = copy.deepcopy(event)
    *parents, last = path.split(".")
    target = event
    for key in parents:
        target = target[key]
    del target[last]
    return event


def with_value(event: dict, path: str, value) -> dict:
    event = copy.deepcopy(event)
    *parents, last = path.split(".")
    target = event
    for key in parents:
        target = target[key]
    target[last] = value
    return event


# ---- MALFORMED_JSON ----------------------------------------------------------


@pytest.mark.parametrize("raw", [b"nope", b'{"seq": ', b"[]", b"null", b'"x"', b"", b"NaN"])
def test_malformed_json(client, raw):
    response = client.post("/decide", content=raw, headers={"content-type": "application/json"})
    assert_error(response, 400, "MALFORMED_JSON")


# ---- MISSING_FIELD -----------------------------------------------------------


@pytest.mark.parametrize("path", ["session_id", "seq", "type", "ts", "received_at",
                                  "customer", "customer.home_geo", "counterparty.first_seen", "rail"])
def test_missing_field(client, sid, path):
    assert_error(post(client, without(transfer(sid, 2), path)), 400, "MISSING_FIELD")


@pytest.mark.parametrize("path", ["amount", "customer", "counterparty.bank", "device_id"])
def test_null_field_is_missing(client, sid, path):
    assert_error(post(client, with_value(transfer(sid, 2), path, None)), 400, "MISSING_FIELD")


def test_missing_config_field_in_session_start(client):
    event = without(session_start(unique()), "config.gap_timeout_ms")
    assert_error(post(client, event), 400, "MISSING_FIELD")


def test_missing_field_in_accounts_item(client):
    event = session_start(unique())
    del event["config"]["accounts"][0]["balance"]
    assert_error(post(client, event), 400, "MISSING_FIELD")


# ---- INVALID_FIELD -----------------------------------------------------------


@pytest.mark.parametrize("path,value", [
    ("seq", "2"), ("seq", 0), ("seq", 2.0), ("seq", True), ("session_id", 7),
    ("amount", True), ("amount", 1000.0), ("amount", 0), ("amount", -5), ("amount", "1000"),
    ("rail", "SWIFT"), ("rail", "npsb"), ("customer.segment", "VIP"), ("customer.age_band", "60"),
    ("customer.avg_monthly_out", False), ("counterparty.first_seen", "2026-13-01"),
    ("counterparty.first_seen", "10/12/2026"), ("customer", "C-1"), ("memo", 5),
])
def test_invalid_field(client, sid, path, value):
    assert_error(post(client, with_value(transfer(sid, 2), path, value)), 400, "INVALID_FIELD")


@pytest.mark.parametrize("ts", ["2026-12-10 23:00:00+06:00", "2026-12-10T23:00:00Z", "2026-12-10T23:00+06:00",
                                "2026-12-10T23:00:00.5+06:00", "2026-02-30T23:00:00+06:00", "yesterday"])
def test_bad_timestamp(client, sid, ts):
    assert_error(post(client, {**transfer(sid, 2), "ts": ts}), 400, "INVALID_FIELD")
    assert_error(post(client, {**transfer(sid, 2), "received_at": ts}), 400, "INVALID_FIELD")


def test_login_success_must_be_bool(client, sid):
    assert_error(post(client, {**login(sid, 2), "success": 0}), 400, "INVALID_FIELD")


@pytest.mark.parametrize("path,value", [
    ("config.gap_timeout_ms", 0), ("config.accounts", []), ("config.hold_capacity_per_hour", -1),
    ("config.rules", []), ("config.rules", "R-1"),
])
def test_invalid_config(client, path, value):
    assert_error(post(client, with_value(session_start(unique()), path, value)), 400, "INVALID_FIELD")


def test_ruleset_missing_or_null_is_missing_field(client, sid):
    assert_error(post(client, without(session_start(unique()), "config.rules")), 400, "MISSING_FIELD")
    update = {**login(sid, 2), "type": "RULES_UPDATE", "rules": None}
    assert_error(post(client, update), 400, "MISSING_FIELD")


def test_ruleset_contents_are_never_validated(client):
    """D8: only 'is it an object' is checked (RL §1.1)."""
    event = session_start(unique())
    event["config"]["rules"] = {"version": "R-x", "default": {"decision": "APPROVE", "reason": "NONE"},
                                "rules": [], "comment": "unexpected extra field"}
    response = post(client, event)
    assert response.status_code == 200 and response.json() == ACK


# ---- UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT -----------------------


def test_unknown_type(client, sid):
    assert_error(post(client, {**login(sid, 2), "type": "LOGOUT"}), 400, "UNKNOWN_TYPE")


def test_unknown_session(client):
    assert_error(post(client, login(unique(), 2)), 400, "UNKNOWN_SESSION")


def test_unknown_account(client, sid):
    assert_error(post(client, transfer(sid, 2, account_id="A-404")), 400, "UNKNOWN_ACCOUNT")


def test_unknown_internal_payee(client, sid):
    event = transfer(sid, 2, rail="INTERNAL")
    event["counterparty"]["account_id"] = "A-404"
    assert_error(post(client, event), 400, "UNKNOWN_ACCOUNT")


def test_known_internal_payee_ok(client, sid):
    event = transfer(sid, 2, rail="INTERNAL")
    event["counterparty"]["account_id"] = "A-2"
    assert post(client, event).status_code == 200


# ---- accepted variants ------------------------------------------------------


def test_missing_memo_ok(client, sid):
    assert post(client, without(transfer(sid, 2), "memo")).status_code == 200


def test_null_memo_ok(client, sid):
    assert post(client, transfer(sid, 2, memo=None)).status_code == 200


def test_unknown_extra_field_ok(client, sid):
    event = transfer(sid, 2, channel="APP")
    event["customer"] = {**event["customer"], "loyalty": "gold"}
    assert post(client, event).status_code == 200


def test_null_first_seen_ok_and_date_ok(client, sid):
    assert post(client, transfer(sid, 2)).status_code == 200
    event = transfer(sid, 3, minute=3)
    event["counterparty"]["first_seen"] = "2025-01-31"
    assert post(client, event).status_code == 200


def test_invalid_event_does_not_take_its_turn(client, sid):
    """D4: a 400 is not stored; the valid seq 2 that follows is processed at once."""
    assert_error(post(client, transfer(sid, 2, amount=0)), 400, "INVALID_FIELD")
    response = post(client, transfer(sid, 2))
    assert response.status_code == 200 and response.json()["decision"] == "APPROVE"
