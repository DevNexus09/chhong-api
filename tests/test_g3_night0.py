"""Night 0 (P-03), seq 6: the facts the spec expects (PS §14, RL §1.7).

The full replayer of tests/nights/ comes in G4; this pins the G3 numbers.
"""

import asyncio
import json
from pathlib import Path

from tests.helpers import http, run, unique

NIGHT0 = json.loads((Path(__file__).parent / "nights" / "night0.json").read_text())


def replay_night0() -> dict[int, dict]:
    """Sends Night 0 under a fresh session id; the ooo block in waves[0].order, 30 ms apart."""
    sid = unique()
    deliveries = [{**d, "event": {**d["event"], "session_id": sid}} for d in NIGHT0["deliveries"]]
    by_seq = {d["event"]["seq"]: d for d in deliveries}
    order = NIGHT0["waves"][0]["order"]

    async def scenario():
        bodies = {}
        async with http() as client:
            async def send(seq, delay=0.0):
                await asyncio.sleep(delay)
                response = await client.post("/decide", json=by_seq[seq]["event"])
                assert response.status_code == by_seq[seq]["status"], response.text
                bodies[seq] = response.json()

            sent_ooo = False
            for d in deliveries:
                if d["wave"] == "seq":
                    await send(d["event"]["seq"])
                elif not sent_ooo:
                    await asyncio.gather(*(send(seq, 0.03 * i) for i, seq in enumerate(order)))
                    sent_ooo = True
        return bodies

    return run(scenario())


def test_night0_seq6_facts_and_decision():
    seq6 = replay_night0()[6]
    assert seq6["facts"] == {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
                             "f.out_count_10m": 0, "f.failed_logins_45m": 2}
    assert seq6["decision"] == "HOLD"
    assert seq6["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert seq6["matched_rules"] == ["R-ATO-03"]
    assert seq6["actions"] == [] and seq6["balance_after"] == 65000


def test_night0_every_body_matches_except_explanation():
    bodies = replay_night0()
    for d in NIGHT0["deliveries"]:
        expected = {k: v for k, v in d["body"].items() if k != "explanation"}
        got = {k: v for k, v in bodies[d["event"]["seq"]].items() if k in expected}
        assert got == expected, d["event"]["seq"]
