"""SQLite helpers: one short-lived connection per unit of work, parameterized SQL only."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from app.config import DB_PATH

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
BUSY_TIMEOUT_MS = 5000  # wait this long for another writer instead of failing at once


def connect() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: no hidden BEGINs; transaction() controls them explicitly.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["name"]
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Use for every read-modify-write (balances, stock, seats).

    BEGIN IMMEDIATE takes the write lock up front, so two requests cannot both
    read the same balance and then both write it. Commits on success, rolls
    back on any exception.
    """
    with closing(connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def fetch_one(sql: str, params: tuple) -> sqlite3.Row | None:
    """A single read outside a write transaction (reads never block on the write lock in WAL)."""
    with closing(connect()) as conn:
        return conn.execute(sql, params).fetchone()


def fetch_all(sql: str, params: tuple) -> list[sqlite3.Row]:
    with closing(connect()) as conn:
        return conn.execute(sql, params).fetchall()


def init_db() -> None:
    """Runs schema.sql. Idempotent because the schema only uses IF NOT EXISTS."""
    with closing(connect()) as conn:
        conn.executescript(SCHEMA_PATH.read_text())
