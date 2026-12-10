"""Per-night ordering (SPEC PS §6, §6.2, §8.4; Decisions D2, D4, D5).

Events are processed strictly in seq order. A later seq waits for the missing one; if
it does not come within gap_timeout_ms, that seq is given up and the night moves on.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

from app.config import error_body
from app.events import ack

logger = logging.getLogger("uvicorn.error")

Result = tuple[int, dict]  # (HTTP status, body)
PAYLOAD_MISMATCH: Result = (409, error_body("PAYLOAD_MISMATCH"))
STALE_SEQ: Result = (409, error_body("STALE_SEQ"))


def fingerprint(event: dict) -> str:
    """Canonical JSON without received_at: two deliveries of one event compare equal (D2)."""
    rest = {k: v for k, v in event.items() if k != "received_at"}
    return json.dumps(rest, sort_keys=True, ensure_ascii=False)


class Sequencer:
    def __init__(self, gap_timeout_ms: int, process: Callable[[dict], Awaitable[dict]]) -> None:
        self.gap_s = gap_timeout_ms / 1000
        self.process = process  # runs one event against the night's state; returns its body
        self.next_seq = 1
        self.done: dict[int, tuple[str, int, dict]] = {}  # seq → (fingerprint, status, body)
        self.given_up: set[int] = set()
        self.waiting: dict[int, tuple[str, dict, asyncio.Future]] = {}  # seq → (fingerprint, event, future)
        self.lock = asyncio.Lock()  # the night lock: one event of this night at a time
        self.timer: asyncio.Task | None = None
        self.timer_seq: int | None = None
        self.tasks: set[asyncio.Task] = set()

    async def handle(self, event: dict) -> Result:
        seq, fp = event["seq"], fingerprint(event)
        if seq in self.done:
            stored_fp, status, body = self.done[seq]
            return (status, body) if stored_fp == fp else PAYLOAD_MISMATCH
        if seq in self.waiting:
            stored_fp, _, future = self.waiting[seq]
            return await asyncio.shield(future) if stored_fp == fp else PAYLOAD_MISMATCH
        if seq < self.next_seq or seq in self.given_up:
            return STALE_SEQ
        future = asyncio.get_running_loop().create_future()
        self.waiting[seq] = (fp, event, future)
        self.spawn(self.drain())
        return await asyncio.shield(future)  # a dropped client never cancels the night's work

    def spawn(self, coro: Awaitable) -> None:
        """Run in its own task, so a cancelled request never interrupts processing."""
        task = asyncio.ensure_future(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def drain(self) -> None:
        """Process every waiting event that is next in line, under the night lock."""
        async with self.lock:
            while self.next_seq in self.waiting:
                seq = self.next_seq
                fp, event, future = self.waiting[seq]
                status, body = await self.run(event)
                self.done[seq] = (fp, status, body)
                del self.waiting[seq]  # only now: a duplicate meanwhile awaits the same future
                self.next_seq += 1
                if not future.done():
                    future.set_result((status, body))
            self.arm_timer()

    async def run(self, event: dict) -> Result:
        try:
            return 200, await self.process(event)
        except Exception:
            logger.exception("processing failed: seq %s", event.get("seq"))
            return 200, ack()

    # ---- gap timer (D5) ------------------------------------------------------

    def arm_timer(self) -> None:
        """A timer runs for next_seq exactly while later seqs are waiting for it."""
        if not self.waiting:
            self.cancel_timer()
            return
        if self.timer_seq == self.next_seq and self.timer is not None and not self.timer.done():
            return  # already counting down for this seq
        self.cancel_timer()
        self.timer_seq = self.next_seq
        self.timer = asyncio.ensure_future(self.gap_timer(self.next_seq))

    def cancel_timer(self) -> None:
        if self.timer is not None and not self.timer.done() and self.timer is not asyncio.current_task():
            self.timer.cancel()
        self.timer, self.timer_seq = None, None

    async def gap_timer(self, seq: int) -> None:
        await asyncio.sleep(self.gap_s)
        async with self.lock:
            if self.next_seq != seq or seq in self.waiting or not self.waiting:
                return  # it arrived, or nothing waits any more
            logger.info("gap timeout: giving up seq %s", seq)
            self.given_up.add(seq)
            self.next_seq += 1
        await self.drain()
