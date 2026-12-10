"""Replays every night in tests/nights/ (Night 0 format, PS §14) against BASE_URL.

- session_id is rewritten to a fresh unique id per run.
- "seq" deliveries are sent one at a time, each waiting for its answer.
- Deliveries of another wave carry "block": i. The first time a block is reached, all
  its deliveries are sent concurrently in the seq order of waves[i].order:
  kind "ooo" 30 ms apart, kind "rush" all at once.
- Plain ACK and error bodies are compared exactly. Other bodies: status, decision,
  reason_codes, matched_rules, actions, balance_after and every expected fact key;
  an extra fact we send is OK only if it is null or not in the keyword table.
  explanation is never compared.
"""

import asyncio
import json
from pathlib import Path

import pytest

from app.features import BUILT_INS, FEATURES
from tests.helpers import ACK, http, run, unique

NIGHTS = sorted((Path(__file__).parent / "nights").glob("*.json"))
STAGGER_S = {"ooo": 0.03, "rush": 0.0}
COMPARED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def load(path: Path) -> dict:
    night = json.loads(path.read_text())
    sid = unique()
    for d in night["deliveries"]:
        d["event"] = {**d["event"], "session_id": sid}
    return night


async def replay(night: dict) -> list[tuple[dict, int, dict]]:
    """Sends the night; returns (delivery, status, body) for every delivery."""
    results: list[tuple[dict, int, dict]] = []
    sent_blocks: set[int] = set()
    async with http() as client:
        async def send(delivery: dict, delay: float = 0.0) -> None:
            await asyncio.sleep(delay)
            response = await client.post("/decide", json=delivery["event"])
            results.append((delivery, response.status_code, response.json()))

        for d in night["deliveries"]:
            if d["wave"] == "seq":
                await send(d)
            elif d["block"] not in sent_blocks:
                sent_blocks.add(d["block"])
                wave = night["waves"][d["block"]]
                block = {x["event"]["seq"]: x for x in night["deliveries"] if x.get("block") == d["block"]}
                stagger = STAGGER_S[wave["kind"]]
                await asyncio.gather(*(send(block[seq], stagger * i) for i, seq in enumerate(wave["order"])))
    return results


def mismatches(expected: dict, got: dict) -> list[str]:
    if expected == ACK or "error" in expected:
        return [] if got == expected else [f"body {got} != {expected}"]
    problems = [f"{k}: {got.get(k)!r} != {expected[k]!r}" for k in COMPARED if k in expected and got.get(k) != expected[k]]
    got_facts, want_facts = got.get("facts") or {}, expected.get("facts") or {}
    problems += [f"facts[{k}]: {got_facts.get(k, '<absent>')!r} != {v!r}"
                 for k, v in want_facts.items() if k not in got_facts or got_facts[k] != v]
    problems += [f"extra fact {k}={v!r}" for k, v in got_facts.items()
                 if k not in want_facts and v is not None and (k in FEATURES or k in BUILT_INS)]
    return problems


@pytest.mark.parametrize("path", NIGHTS, ids=[p.stem for p in NIGHTS])
def test_night(path):
    night = load(path)
    report = []
    for delivery, status, body in run(replay(night)):
        seq = delivery["event"]["seq"]
        if status != delivery["status"]:
            report.append(f"seq {seq}: status {status} != {delivery['status']} ({body})")
        report += [f"seq {seq}: {p}" for p in mismatches(delivery["body"], body)]
    assert not report, "\n".join(report)


def test_night0_waves_are_ooo_seq_4_then_3():
    night = json.loads((Path(__file__).parent / "nights" / "night0.json").read_text())
    assert night["waves"] == [{"kind": "ooo", "order": [4, 3]}]
    assert [d["event"]["seq"] for d in night["deliveries"] if d["wave"] == "ooo"] == [3, 4]
