"""Night state (SPEC PS §6, §7.7, §10). One Night per session_id, all in memory."""

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

from app.sequencer import Sequencer


@dataclass(frozen=True)
class Past:
    """One processed event of the night's history, with its ts parsed (Dhaka time)."""

    seq: int
    event: dict
    ts: datetime


@dataclass(frozen=True)
class Hold:
    """An open HOLD: amount reserved on account_id; receiver is the INTERNAL payee, if any."""

    account_id: str
    amount: int
    receiver: str | None


@dataclass
class Night:
    session_id: str
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    balances: dict[str, int]  # account_id → available balance
    ruleset: object = None  # live CompiledRuleset; installed when SESSION_START is processed
    compiling: dict[int, object] = field(default_factory=dict)  # seq → CompiledRuleset started at arrival
    arrived: dict[int, float] = field(default_factory=dict)  # seq → monotonic time of first arrival
    history: list[Past] = field(default_factory=list)
    events_by_seq: dict[int, dict] = field(default_factory=dict)  # processed events
    frozen: set[str] = field(default_factory=set)
    holds: dict[int, Hold] = field(default_factory=dict)  # seq → open hold
    holds_per_hour: dict[tuple, int] = field(default_factory=dict)  # (date, hour) → final HOLDs
    confirmed_fraud: set[str] = field(default_factory=set)  # payee account ids
    ended_at: float | None = None  # monotonic time its SESSION_END was processed
    sequencer: Sequencer | None = None

    @property
    def account_ids(self) -> frozenset[str]:
        return frozenset(self.balances)


NIGHTS: dict[str, Night] = {}
ENDED_NIGHT_TTL_S = 30 * 60  # memory: an ended night is dropped 30 minutes after SESSION_END


def drop_ended_nights(now: float | None = None) -> list[str]:
    """Forget nights whose SESSION_END was processed more than 30 minutes ago."""
    now = time.monotonic() if now is None else now
    expired = [sid for sid, n in NIGHTS.items() if n.ended_at is not None and now - n.ended_at > ENDED_NIGHT_TTL_S]
    for sid in expired:
        del NIGHTS[sid]
    return expired


def accounts_of(session_id: str) -> frozenset[str] | None:
    """The night's account ids, or None if this session has had no SESSION_START."""
    night = NIGHTS.get(session_id)
    return night.account_ids if night else None


def open_night(start: dict, process: Callable[["Night", dict], Awaitable[dict]]) -> Night:
    """Create and register a Night from a valid SESSION_START (PS §7.7).

    process(night, event) handles one in-order event (app.pipeline.process).
    """
    drop_ended_nights()  # a cheap sweep each time a night opens
    config = start["config"]
    night = Night(
        session_id=start["session_id"],
        hold_capacity_per_hour=config["hold_capacity_per_hour"],
        gap_timeout_ms=config["gap_timeout_ms"],
        balances={a["account_id"]: a["balance"] for a in config["accounts"]},
    )
    night.sequencer = Sequencer(config["gap_timeout_ms"], lambda event: process(night, event))
    NIGHTS[night.session_id] = night
    return night
