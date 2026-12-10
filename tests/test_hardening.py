"""Hardening: load + determinism, crash fallback, the 7.5 s wait cap, ended-night cleanup."""

import asyncio
import random
import time

import pytest

from app import features, night as night_module, pipeline
from app.night import NIGHTS, drop_ended_nights, open_night
from tests.helpers import (
    ACK, assert_error, http, login, run, ruleset, salary, session_start, transfer, unique, verdict,
)

HOLD_5000 = "If the amount is at least 5000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest."
OUT15 = ("If this account has made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
         "in the 15 minutes before this one, decline it as mule activity, and don't check any further rules.")
SUM30 = ("If the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the "
         "30 minutes before this one, including this one, add up to more than 50000 Taka, decline it as mule activity, "
         "and don't check any further rules.")


# ---- 1. load: 5 nights in parallel, rush + out-of-order waves, 3 runs -------------


def at(minute: int, second: int) -> str:
    return f"2026-12-10T23:{minute:02d}:{second:02d}+06:00"


def timed(event: dict, minute: int, second: int) -> dict:
    return {**event, "ts": at(minute, second), "received_at": at(minute, second)}


def night_script(sid: str) -> list[tuple[str, list[dict], list[int]]]:
    """[(kind, events, send order)]: one SESSION_START, an ooo wave, a 30-request rush,
    another ooo wave with verdicts, SESSION_END. Same script for every night."""
    rules = ruleset(SUM30, OUT15, HOLD_5000)
    start = session_start(sid, accounts={"A-1": 20000, "A-2": 5000}, rules=rules, capacity=2)
    wave1 = [timed(login(sid, 2), 1, 0), timed(login(sid, 3, success=True), 2, 0),
             timed(transfer(sid, 4, amount=6000), 3, 0), timed(salary(sid, 5, 500, account="A-1"), 4, 0)]
    rush = []
    for i in range(30):  # seq 6..35, one second apart
        seq = 6 + i
        if i % 7 == 3:
            event = salary(sid, seq, 300, account="A-1")
        elif i % 5 == 0:
            event = transfer(sid, seq, amount=6000)
        else:
            event = transfer(sid, seq, amount=700 + 100 * (i % 4))
        rush.append(timed(event, 10, i))
    wave2 = [timed(verdict(sid, 36, 4, "FRAUD"), 20, 0), timed(transfer(sid, 37, amount=900), 21, 0),
             timed(verdict(sid, 38, 6, "LEGIT"), 22, 0), timed(transfer(sid, 39, amount=800), 23, 0)]
    end = timed({**login(sid, 40), "type": "SESSION_END"}, 40, 0)
    del end["customer"], end["device_id"], end["geo"], end["success"]
    shuffled = [e["seq"] for e in rush]
    random.Random(7).shuffle(shuffled)
    return [("seq", [start], [1]), ("ooo", wave1, [5, 3, 4, 2]), ("rush", rush, shuffled),
            ("ooo", wave2, [39, 37, 38, 36]), ("seq", [end], [40])]


async def play_night(client) -> list[tuple[int, int, dict, float]]:
    """Plays one night; returns (seq, status, body, seconds) per request."""
    sid = unique()
    results = []

    async def send(event: dict, delay: float) -> None:
        await asyncio.sleep(delay)
        started = time.monotonic()
        response = await client.post("/decide", json=event)
        results.append((event["seq"], response.status_code, response.json(), time.monotonic() - started))

    for kind, events, order in night_script(sid):
        by_seq = {e["seq"]: e for e in events}
        stagger = 0.03 if kind == "ooo" else 0.0
        await asyncio.gather(*(send(by_seq[seq], stagger * i) for i, seq in enumerate(order)))
    return results


def comparable(results) -> dict[int, tuple[int, dict]]:
    return {seq: (status, body) for seq, status, body, _ in results}


async def play_night_own_client() -> list[tuple[int, int, dict, float]]:
    """One client per night, like separate grader streams: a shared client pool (100
    connections) would queue the 150 rush requests client-side past the gap timeout."""
    async with http() as client:
        return await play_night(client)


def test_load_five_parallel_nights_three_runs_are_identical():
    async def one_run():
        return await asyncio.gather(*(play_night_own_client() for _ in range(5)))

    runs = [run(one_run()) for _ in range(3)]
    nights = [night for nights in runs for night in nights]
    for results in nights:
        assert len(results) == 40
        for seq, status, body, seconds in results:
            assert status < 500, (seq, body)
            assert seconds < 2.0, (seq, seconds)  # no gaps in this script
            if body.get("balance_after") is not None:
                assert body["balance_after"] >= 0, (seq, body)
    first = comparable(nights[0])
    assert all(comparable(n) == first for n in nights[1:])  # determinism and isolation
    decisions = {body["decision"] for status, body in first.values()}
    assert {"APPROVE", "HOLD", "DECLINE", "ACK"} <= decisions  # the script exercises every path


# ---- 2. a crash never stalls the night ----------------------------------------------


def in_process(events: list[dict]) -> list[tuple[int, dict]]:
    """Runs events through the real sequencer + pipeline in this process, in order."""
    async def scenario():
        night = open_night(events[0], pipeline.process)
        answers = []
        for event in events:
            pipeline.on_arrival(night, event)
            answers.append(await night.sequencer.handle(event))
        return answers
    return run(scenario())


def boom(*args, **kwargs):
    raise RuntimeError("injected failure")


def test_crash_in_rules_answers_the_default_through_steps_5_to_7(monkeypatch):
    monkeypatch.setattr(features, "fact_values", boom)
    sid = unique()
    rules = ruleset(HOLD_5000, default=("HOLD", "MULE_ACTIVITY"))
    events = [session_start(sid, rules=rules, capacity=1), transfer(sid, 2, amount=1000),
              transfer(sid, 3, amount=1000, minute=3), login(sid, 4, minute=4), transfer(sid, 5, amount=99999, minute=5)]
    answers = in_process(events)
    assert [status for status, _ in answers] == [200] * 5
    first, second, ack, broke = (body for _, body in answers[1:])
    assert (first["decision"], first["reason_codes"], first["balance_after"]) == ("HOLD", ["MULE_ACTIVITY"], 79000)
    assert (second["decision"], second["reason_codes"], second["balance_after"]) == (
        "APPROVE", ["HOLD_CAPACITY_EXCEEDED"], 78000)  # step 5 still applies
    assert ack == ACK
    assert broke["reason_codes"] == ["INSUFFICIENT_FUNDS"]  # steps 2-3 still apply


def test_crash_in_a_non_money_event_is_acked_and_the_night_goes_on(monkeypatch):
    monkeypatch.setattr(pipeline, "apply_verdict", boom)
    sid = unique()
    events = [session_start(sid), verdict(sid, 2, 1, "FRAUD"), transfer(sid, 3, amount=500)]
    answers = in_process(events)
    assert answers[1] == (200, ACK)
    assert answers[2][0] == 200 and answers[2][1]["balance_after"] == 79500


# ---- 3. a waiting request never hangs past 7.5 s ------------------------------------


def test_waiting_request_is_answered_by_7_5_s_even_with_a_long_gap_timeout():
    async def scenario():
        async with http() as client:
            sid = unique()
            await client.post("/decide", json=session_start(sid, gap_ms=20000))
            started = time.monotonic()
            three = await client.post("/decide", json=login(sid, 3, minute=3))  # seq 2 never sent
            waited = time.monotonic() - started
            late_two = await client.post("/decide", json=login(sid, 2, minute=2))
            return three, waited, late_two

    three, waited, late_two = run(scenario())
    assert three.status_code == 200 and three.json() == ACK
    assert 7.3 <= waited < 8.0
    assert_error(late_two, 409, "STALE_SEQ")


# ---- 4. memory: ended nights are dropped after 30 minutes ---------------------------


def test_ended_nights_are_dropped_after_30_minutes():
    async def scenario():
        sids = [unique() for _ in range(3)]
        nights = [open_night(session_start(sid), pipeline.process) for sid in sids]
        for n, sid in zip(nights, sids):
            pipeline.on_arrival(n, session_start(sid))
            await n.sequencer.handle(session_start(sid))
        end = {**login(sids[0], 2), "type": "SESSION_END"}
        await nights[0].sequencer.handle(end)
        return sids, nights

    sids, nights = run(scenario())
    assert nights[0].ended_at is not None and nights[1].ended_at is None
    now = nights[0].ended_at + night_module.ENDED_NIGHT_TTL_S + 1
    nights[1].ended_at = now - 600  # ended 10 minutes ago: kept
    dropped = drop_ended_nights(now)
    assert sids[0] in dropped and sids[0] not in NIGHTS
    assert sids[1] in NIGHTS and sids[2] in NIGHTS


@pytest.fixture(autouse=True)
def _forget_in_process_nights():
    yield
    NIGHTS.clear()  # in-process nights only; the server under test is another process


def test_a_validator_crash_is_still_a_json_400(monkeypatch):
    from fastapi.testclient import TestClient

    from app.routes import decide
    from main import app

    monkeypatch.setattr(decide, "validate", boom)
    response = TestClient(app).post("/decide", json=login(unique(), 2))
    assert_error(response, 400, "INVALID_FIELD")


def test_a_crash_after_validation_is_a_json_500_not_a_hang(monkeypatch):
    from fastapi.testclient import TestClient

    from app.routes import decide
    from main import app

    monkeypatch.setattr(decide, "open_night", boom)
    response = TestClient(app).post("/decide", json=session_start(unique()))
    assert_error(response, 500, "INTERNAL_ERROR")
