"""Shared assertions and data builders for the tests."""

import uuid


def assert_error(response, status_code: int, code: str) -> dict:
    """Asserts {"error": {"code": code, "message": <non-empty str>}} and nothing else.

    Mirrors error_body() in app/config.py: change both together if SPEC's envelope differs.
    """
    assert response.status_code == status_code, response.text
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    message = body["error"]["message"]
    assert isinstance(message, str) and message.strip()
    return body


def unique(prefix: str = "") -> str:
    """The DB is shared (local reruns, production), so every created value must be unique."""
    return f"{prefix}{uuid.uuid4().hex[:10]}"
