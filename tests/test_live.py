"""Template checks against BASE_URL: /health and framework errors are JSON in the flat shape."""

import pytest

from tests.helpers import assert_error


def test_health_returns_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/nope", "/docs", "/redoc", "/openapi.json"])
def test_unknown_route_returns_404_json(client, path):
    assert_error(client.get(path), 404, "NOT_FOUND")


def test_wrong_method_returns_405_json(client):
    assert_error(client.post("/health"), 405, "METHOD_NOT_ALLOWED")
    assert_error(client.get("/decide"), 405, "METHOD_NOT_ALLOWED")


def test_trailing_slash_is_404_not_redirect(client):
    assert_error(client.get("/health/"), 404, "NOT_FOUND")
    assert_error(client.post("/decide/", json={}), 404, "NOT_FOUND")
