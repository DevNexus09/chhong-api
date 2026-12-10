import pytest

from app import db


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    with db.transaction() as conn:
        conn.execute("CREATE TABLE t (n INTEGER)")


def count_rows() -> int:
    with db.transaction() as conn:
        return conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]


def test_transaction_commits_on_success():
    with db.transaction() as conn:
        conn.execute("INSERT INTO t (n) VALUES (?)", (1,))
    assert count_rows() == 1


def test_transaction_rolls_back_on_error():
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO t (n) VALUES (?)", (1,))
            raise RuntimeError("boom")
    assert count_rows() == 0


def test_connection_pragmas():
    with db.transaction() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
