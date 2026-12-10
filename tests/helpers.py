"""Shared assertions and event builders. Every test uses a fresh unique session_id."""

import asyncio
import time
import uuid

import httpx

from tests.conftest import BASE_URL

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
TS = "2026-12-10T23:{:02d}:00+06:00"  # minute m of 23:xx, Dhaka time

CUSTOMER = {
    "id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1460,
    "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi",
}
RULES = {"version": "R-0", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}


def assert_error(response: httpx.Response, status_code: int, code: str) -> None:
    """Asserts exactly {"error": code} with the given status (PS §8.4)."""
    assert response.status_code == status_code, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"error": code}


def unique(prefix: str = "S-") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


def envelope(sid: str, seq: int, type_: str, minute: int) -> dict:
    ts = TS.format(minute)
    return {"session_id": sid, "seq": seq, "type": type_, "ts": ts, "received_at": ts}


def session_start(sid: str, accounts: dict[str, int] | None = None, gap_ms: int = 1500) -> dict:
    accounts = accounts or {"A-1": 80000, "A-2": 1000}
    config = {
        "night_start": TS.format(0), "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5, "gap_timeout_ms": gap_ms,
        "accounts": [{"account_id": a, "customer_id": "C" + a[1:], "balance": b} for a, b in accounts.items()],
        "rules": RULES,
    }
    return {**envelope(sid, 1, "SESSION_START", 0), "config": config}


def login(sid: str, seq: int, minute: int = 1, success: bool = False) -> dict:
    return {**envelope(sid, seq, "LOGIN", minute), "customer": CUSTOMER,
            "device_id": "D-1", "geo": "Dhaka", "success": success}


def transfer(sid: str, seq: int, amount: int = 1000, minute: int = 2, **extra) -> dict:
    event = {
        **envelope(sid, seq, "TRANSFER", minute), "customer": CUSTOMER, "account_id": "A-1",
        "amount": amount, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "X-9", "bank": "Eastern Bank", "name": "Rakib", "first_seen": None},
        "memo": "rent",
    }
    return {**event, **extra}


def run(coro):
    """Tests are plain functions; this runs one async scenario to completion."""
    return asyncio.run(coro)


def http() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=BASE_URL, timeout=10)


async def timed_post(client: httpx.AsyncClient, event: dict, delay: float = 0.0) -> tuple[httpx.Response, float]:
    """POST /decide after `delay` seconds; returns the response and the seconds it took."""
    await asyncio.sleep(delay)
    start = time.monotonic()
    response = await client.post("/decide", json=event)
    return response, time.monotonic() - start


async def start_night(client: httpx.AsyncClient, **kwargs) -> str:
    sid = unique()
    response = await client.post("/decide", json=session_start(sid, **kwargs))
    assert response.status_code == 200 and response.json() == ACK, response.text
    return sid
