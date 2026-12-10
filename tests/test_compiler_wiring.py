"""The real compiler behind /decide: cache → deterministic parser → LLM.

1. A NEW paraphrase of Night 0's R-ATO-02 is parsed (no API call) and enforced.
2. A text the parser can't read goes to the LLM; skipped when no API key is set.
"""

import asyncio
import time

import pytest

from app import compiler, pipeline
from app.compiler import llm
from app.compiler.settings import setting
from app.night import NIGHTS, open_night
from app.rule_parser import parse
from tests.helpers import ACK, CUSTOMER, envelope, http, ruleset, run, session_start, transfer, unique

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
ATO_02_PARAPHRASE = (
    "Decline it as an account takeover, freeze the account, and don't check any further rules when all of "
    "these are true: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee the "
    "customer has never paid before, and either the amount is at least 50000 Taka or this account made 1 or more "
    "outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one.")

LLM_ONLY = ("Hold it for the analysts as card testing and keep checking the rest whenever this card has been "
            "used for more than 2 card payments in the 10 minutes before this one.")


def sim_swap(sid: str, seq: int, minute: int) -> dict:
    return {**envelope(sid, seq, "SIM_SWAP", minute), "customer": CUSTOMER}


def card(sid: str, seq: int, minute: int) -> dict:
    return {**envelope(sid, seq, "CARD_TXN", minute), "customer": CUSTOMER, "account_id": "A-1", "amount": 50,
            "card_id": "CARD-9", "merchant": {"id": "M-1", "category": "GAMES", "country": "SG"}, "entry_mode": "ONLINE"}


async def play(events: list[dict]) -> list[tuple[dict, float]]:
    """Sends events in order; returns (body, seconds) for each."""
    results = []
    async with http() as client:
        for event in events:
            started = time.monotonic()
            response = await client.post("/decide", json=event)
            assert response.status_code == 200, response.text
            results.append((response.json(), time.monotonic() - started))
    return results


def test_new_paraphrase_of_r_ato_02_is_parsed_without_an_api_call_and_enforced():
    assert parse(ATO_02_PARAPHRASE) == ATO_02  # the parser reads it: the compiler makes no API call
    sid = unique()
    rules = ruleset(ATO_02_PARAPHRASE)
    events = [session_start(sid, rules=rules), sim_swap(sid, 2, minute=10), transfer(sid, 3, amount=60000, minute=30)]
    (start, _), (swap, _), (declined, seconds) = run(play(events))
    assert start == ACK and swap == ACK
    assert declined["decision"] == "DECLINE" and declined["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert declined["matched_rules"] == ["R-1"]
    assert declined["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert declined["facts"] == {"f.mins_since_sim_swap": 20, "counterparty.is_new": True, "f.out_count_10m": 0}
    assert seconds < 1.0  # no model call on the way


HAS_KEY = bool(setting("GROQ_API_KEY") or setting("GEMINI_API_KEY"))


@pytest.mark.skipif(not HAS_KEY, reason="no GROQ_API_KEY / GEMINI_API_KEY set")
def test_a_text_the_parser_cannot_read_is_compiled_by_the_llm():
    assert parse(LLM_ONLY) is None  # so it must go to the model
    sid = unique()
    events = [session_start(sid, rules=ruleset(LLM_ONLY))] + [card(sid, seq, minute=seq) for seq in (2, 3, 4, 5)]
    results = run(play(events))
    first_money_seconds = results[1][1]
    print(f"\nfirst money event after the rules change (LLM compile): {first_money_seconds:.2f} s")
    decisions = [(body["decision"], body.get("facts")) for body, _ in results[1:]]
    assert decisions == [("APPROVE", {"f.card_count_10m": 0}), ("APPROVE", {"f.card_count_10m": 1}),
                         ("APPROVE", {"f.card_count_10m": 2}), ("HOLD", {"f.card_count_10m": 3})], decisions
    assert first_money_seconds < 7.0


# ---- failures never crash, never 422, never block other nights (in-process) -----------

@pytest.fixture(autouse=True)
def _clean_compiler_state():
    yield
    NIGHTS.clear()
    compiler._in_flight.clear()
    compiler._last_start.clear()


def fresh_text(tag: str) -> str:
    """A text the parser can't read and no cache holds: it must go to the model."""
    return f"Hold it for the analysts as card testing and keep checking the rest whenever the {tag} {unique()} glows."


async def night_with(text: str, events_after: list) -> list[tuple[int, dict]]:
    sid = unique()
    start = session_start(sid, rules=ruleset(text, default=("APPROVE", "NONE")))
    night = open_night(start, pipeline.process)
    answers = []
    for event in [start] + [build(sid) for build in events_after]:
        pipeline.on_arrival(night, event)
        answers.append(await night.sequencer.handle(event))
    return answers


@pytest.mark.parametrize("failure", [llm.LlmError("rate", "429 too many requests"), llm.LlmError("too_large", "413"),
                                     llm.LlmError("busy", "503"), RuntimeError("network down")])
def test_api_failure_makes_the_rule_never_for_that_event(monkeypatch, failure):
    async def broken(messages):
        raise failure
    monkeypatch.setattr(llm, "complete", broken)
    answers = run(night_with(fresh_text("lamp"), [lambda sid: transfer(sid, 2)]))
    assert answers[0] == (200, ACK)  # the SESSION_START: an ACK, never a 422
    status, body = answers[1]
    assert status == 200 and body["decision"] == "APPROVE" and body["matched_rules"] == []


def test_a_slow_compile_never_blocks_another_night(monkeypatch):
    async def slow(messages):
        await asyncio.sleep(3)
        raise llm.LlmError("timeout", "slow model")
    monkeypatch.setattr(llm, "complete", slow)

    async def scenario():
        slow_night = asyncio.create_task(night_with(fresh_text("moon"), [lambda sid: transfer(sid, 2)]))
        await asyncio.sleep(0.05)
        started = time.monotonic()
        quick = await night_with(ruleset_text_parsed(), [lambda sid: transfer(sid, 2)])
        quick_seconds = time.monotonic() - started
        slow_answers = await slow_night
        return quick, quick_seconds, slow_answers

    quick, quick_seconds, slow_answers = run(scenario())
    assert quick_seconds < 0.5  # the other night didn't wait for the slow compile
    assert quick[1][1]["decision"] == "HOLD"
    assert slow_answers[1][1]["decision"] == "APPROVE"  # waited for the model, then NEVER


def ruleset_text_parsed() -> str:
    return "If the amount is at least 500 Taka, hold it for the analysts as card testing, and keep checking the rest."
