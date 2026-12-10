"""G1 sequencer (PS §6, §6.2, §8.4; D2, D5): duplicates, order, gap timeout, isolation."""

import asyncio

from tests.helpers import ACK, assert_error, http, login, run, session_start, start_night, timed_post, transfer

GAP_S = 1.5


def test_duplicate_gets_identical_body_and_changed_payload_is_409():
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            first, _ = await timed_post(client, transfer(sid, 2))
            again, _ = await timed_post(client, {**transfer(sid, 2), "received_at": "2026-12-10T23:09:59+06:00"})
            changed, _ = await timed_post(client, transfer(sid, 2, amount=999))
            return first, again, changed

    first, again, changed = run(scenario())
    assert first.status_code == again.status_code == 200
    assert again.content == first.content  # byte for byte (D2: received_at ignored)
    assert_error(changed, 409, "PAYLOAD_MISMATCH")


def test_duplicate_session_start_is_acked_and_changed_one_is_409():
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            same, _ = await timed_post(client, session_start(sid))
            other, _ = await timed_post(client, session_start(sid, gap_ms=2000))
            return same, other

    same, other = run(scenario())
    assert same.status_code == 200 and same.json() == ACK
    assert_error(other, 409, "PAYLOAD_MISMATCH")


def test_seq_4_before_seq_3_both_answered_in_order():
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            await timed_post(client, login(sid, 2, minute=1))
            return await asyncio.gather(
                timed_post(client, login(sid, 4, minute=4)),
                timed_post(client, login(sid, 3, minute=3), delay=0.05),
            )

    (four, four_s), (three, three_s) = run(scenario())
    assert four.status_code == three.status_code == 200
    assert four.json() == three.json() == ACK
    assert 0.04 <= four_s < GAP_S  # seq 4 waited for seq 3, not for the gap timeout


def test_duplicate_of_a_waiting_seq_shares_its_answer():
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            return await asyncio.gather(
                timed_post(client, login(sid, 3, minute=3)),
                timed_post(client, login(sid, 3, minute=3), delay=0.02),
                timed_post(client, {**login(sid, 3, minute=3), "geo": "Khulna"}, delay=0.04),
                timed_post(client, login(sid, 2, minute=2), delay=0.1),
            )

    (a, _), (b, _), (c, c_s), (two, _) = run(scenario())
    assert a.status_code == b.status_code == two.status_code == 200
    assert a.content == b.content
    assert_error(c, 409, "PAYLOAD_MISMATCH")
    assert c_s < 0.05  # a mismatch never waits


def test_lost_seq_is_given_up_after_gap_timeout_then_stale():
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            three = await timed_post(client, login(sid, 3, minute=3))  # seq 2 never sent
            late_two = await timed_post(client, login(sid, 2, minute=2))
            return three, late_two

    (three, three_s), (late_two, late_s) = run(scenario())
    assert three.status_code == 200 and three.json() == ACK
    assert GAP_S - 0.1 <= three_s < GAP_S + 1.0
    assert_error(late_two, 409, "STALE_SEQ")
    assert late_s < 0.5


def test_gap_timer_restarts_for_the_next_missing_seq():
    """Seqs 2 and 4 lost; seq 3 and 5 sent: 3 waits one gap, 5 waits another (D5)."""
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            return await asyncio.gather(
                timed_post(client, login(sid, 3, minute=3)),
                timed_post(client, login(sid, 5, minute=5), delay=0.05),
            )

    (three, three_s), (five, five_s) = run(scenario())
    assert three.status_code == five.status_code == 200
    assert GAP_S - 0.1 <= three_s < GAP_S + 1.0
    assert 2 * GAP_S - 0.2 <= five_s < 2 * GAP_S + 1.5


def test_old_seq_already_processed_is_duplicate_not_stale():
    async def scenario():
        async with http() as client:
            sid = await start_night(client)
            await timed_post(client, login(sid, 2))
            await timed_post(client, login(sid, 3, minute=3))
            again, _ = await timed_post(client, login(sid, 2))
            return again

    again = run(scenario())
    assert again.status_code == 200 and again.json() == ACK


def test_two_nights_interleaved_stay_isolated():
    async def scenario():
        async with http() as client:
            a, b = await asyncio.gather(start_night(client), start_night(client))
            # Same seq numbers, different payloads, sent at the same time, out of order.
            results = await asyncio.gather(
                timed_post(client, transfer(a, 3, amount=300, minute=3)),
                timed_post(client, login(b, 3, minute=3)),
                timed_post(client, login(a, 2), delay=0.03),
                timed_post(client, transfer(b, 2, amount=200), delay=0.03),
            )
            repeats = await asyncio.gather(
                timed_post(client, transfer(a, 3, amount=300, minute=3)),
                timed_post(client, transfer(b, 2, amount=200)),
                timed_post(client, transfer(a, 2, amount=200)),  # a's seq 2 was a LOGIN
            )
            return results, repeats

    results, repeats = run(scenario())
    (a3, a3_s), (b3, _), (a2, _), (b2, _) = results
    assert all(r.status_code == 200 for r in (a3, b3, a2, b2))
    assert a3.json()["decision"] == "APPROVE" and b3.json() == ACK
    assert a2.json() == ACK and b2.json()["decision"] == "APPROVE"
    assert a3_s < 1.0  # neither night waited on the other
    assert repeats[0][0].content == a3.content
    assert repeats[1][0].content == b2.content
    assert_error(repeats[2][0], 409, "PAYLOAD_MISMATCH")
