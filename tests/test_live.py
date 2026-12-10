"""Template checks. The first part runs against BASE_URL (local server or production).

The in-process parts below use a throwaway FastAPI app: the template has no POST
route or {id} route, so body validation, ApiError and parse_id cannot be reached
over the network until SPEC's routes exist.
"""

import logging
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import Field

from app.errors import ApiError, register_error_handlers
from app.ids import parse_id
from app.models.base import ContestModel
from app.models.example import ExampleEventModel
from main import app as real_app
from tests.helpers import assert_error

MAX_ID = 2**63 - 1

# --- Live: BASE_URL ---------------------------------------------------------


def test_health_returns_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/nope", "/does-not-exist", "/docs", "/redoc"])
def test_unknown_route_returns_404_json(client, path):
    assert_error(client.get(path), 404, "NOT_FOUND")


def test_wrong_method_returns_405_json(client):
    assert_error(client.post("/health"), 405, "METHOD_NOT_ALLOWED")


def test_trailing_slash_is_404_not_redirect(client):
    # httpx does not follow redirects, so a 307 would show up here.
    assert_error(client.get("/health/"), 404, "NOT_FOUND")


def api_routes(routes) -> list[APIRoute]:
    # FastAPI 0.165 wraps include_router() in _IncludedRouter; walk into it.
    found = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "original_router"):
            found.extend(api_routes(route.original_router.routes))
    return found


# The next three cover every route the app defines, so new routes are checked
# without editing these tests.
def built_routes() -> list[tuple[str, str]]:
    """(method, path template) for every route in main.app."""
    return [(m, r.path) for r in api_routes(real_app.routes) for m in sorted(r.methods)]


def fill_ids(template: str) -> str:
    return "/".join("1" if part.startswith("{") else part for part in template.split("/"))


def test_every_route_rejects_trailing_slash_with_404(client):
    for method, template in built_routes():
        assert_error(client.request(method, fill_ids(template) + "/"), 404, "NOT_FOUND")


def test_every_route_rejects_an_unsupported_method_with_405(client):
    for template in {t for _, t in built_routes()}:
        allowed = {m for m, t in built_routes() if t == template}
        wrong = next(m for m in ["DELETE", "PATCH", "PUT", "POST", "GET"] if m not in allowed)
        # SPEC only requires the status and code; the Allow header is not checked
        # (Starlette lists only the first matching route's methods).
        assert_error(client.request(wrong, fill_ids(template)), 405, "METHOD_NOT_ALLOWED")


@pytest.mark.parametrize("raw", [b'{"x": ', b"[]", b"null", b""])
def test_every_body_route_rejects_malformed_json_with_400(client, raw):
    paths = [(m, fill_ids(r.path)) for r in api_routes(real_app.routes) if r.body_field for m in r.methods]
    if not paths:
        pytest.skip("no route with a request body yet")
    for method, path in paths:
        response = client.request(method, path, content=raw, headers={"content-type": "application/json"})
        assert_error(response, 400, "VALIDATION_ERROR")


def test_every_route_declares_a_response_model():
    routes = api_routes(real_app.routes)
    assert routes
    assert all(r.response_model is not None for r in routes), [r.path for r in routes if r.response_model is None]


def test_real_app_does_not_redirect_trailing_slashes():
    assert real_app.router.redirect_slashes is False


# --- In-process: error handlers, ApiError, parse_id, model rules -------------


class Probe(ContestModel):
    name: str = Field(min_length=1, max_length=5)
    quantity: int


probe_app = FastAPI()
register_error_handlers(probe_app)


@probe_app.post("/probe", response_model=Probe)
def probe(payload: Probe) -> Probe:
    return payload


@probe_app.get("/things/{thing_id}")
def get_thing(thing_id: str) -> dict:
    return {"id": parse_id(thing_id, "Thing")}


@probe_app.get("/conflict")
def conflict() -> dict:
    raise ApiError(409, "ALREADY_EXISTS", "Item already exists")


@probe_app.get("/boom")
def boom() -> dict:
    raise RuntimeError("secret internal detail")


probe_client = TestClient(probe_app, raise_server_exceptions=False)
VALID = {"name": "Rina", "quantity": 2}
JSON = {"content-type": "application/json"}


@pytest.mark.parametrize("raw", [b'{"name": ', b"[]", b'"x"', b"null", b""])
def test_malformed_or_non_object_body_is_400(raw):
    assert_error(probe_client.post("/probe", content=raw, headers=JSON), 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("body", [{"name": "Rina"}, {**VALID, "quantity": None}, {**VALID, "name": None}])
def test_missing_or_null_field_is_400(body):
    assert_error(probe_client.post("/probe", json=body), 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("quantity", ["5", True, 2.5, 5.0])
def test_int_field_accepts_only_json_integers(quantity):
    assert_error(probe_client.post("/probe", json={**VALID, "quantity": quantity}), 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("name", [123, "   ", "toolong"])
def test_string_must_be_string_and_length_is_after_trim(name):
    assert_error(probe_client.post("/probe", json={**VALID, "name": name}), 400, "VALIDATION_ERROR")


def test_string_is_trimmed_and_extra_fields_ignored():
    response = probe_client.post("/probe", json={"name": "  Rina  ", "quantity": 2, "extra": "x"})
    assert response.status_code == 200
    assert response.json() == {"name": "Rina", "quantity": 2}


def test_api_error_gives_its_status_and_code():
    body = assert_error(probe_client.get("/conflict"), 409, "ALREADY_EXISTS")
    assert body["error"]["message"] == "Item already exists"


def test_unhandled_exception_is_500_logged_not_leaked(caplog):
    with caplog.at_level(logging.ERROR):
        response = probe_client.get("/boom")
    assert_error(response, 500, "INTERNAL_ERROR")
    assert "secret" not in response.text
    assert "secret internal detail" in caplog.text  # traceback is logged


@pytest.mark.parametrize("raw,expected", [("1", 1), ("01", 1), ("42", 42), (str(MAX_ID), MAX_ID), ("0" * 5000 + "42", 42)])
def test_parse_id_accepts_positive_integers(raw, expected):
    response = probe_client.get(f"/things/{raw}")
    assert response.status_code == 200
    assert response.json() == {"id": expected}


@pytest.mark.parametrize(
    "raw",
    ["abc", "0", "00", "-1", "+1", "1.0", "1e2", "1_0", "%201", "1%20", "1%0A", "٣", "²", str(MAX_ID + 1), "1" * 30, "9" * 5000],
)
def test_parse_id_rejects_everything_else_with_404(raw):
    # never 400/422/500; "٣" and "²" would slip through \d or str.isdigit
    assert_error(probe_client.get(f"/things/{raw}"), 404, "NOT_FOUND")


# --- Strict-mode trap -------------------------------------------------------


class PlainStrictDatetime(ContestModel):
    starts_at: datetime  # no override: shows the trap itself


trap_app = FastAPI()
register_error_handlers(trap_app)


@trap_app.post("/event")
def create_event(payload: ExampleEventModel) -> ExampleEventModel:
    return payload


@trap_app.post("/plain")
def create_plain(payload: PlainStrictDatetime) -> PlainStrictDatetime:
    return payload


trap_client = TestClient(trap_app)
EVENT = {"starts_at": "2026-12-10T18:00:00Z", "status": "active", "quantity": 5}


def test_strict_model_accepts_json_datetime_and_literal():
    response = trap_client.post("/event", json=EVENT)
    assert response.status_code == 200
    assert response.json() == EVENT


def test_strict_model_still_rejects_numeric_string_for_int():
    assert_error(trap_client.post("/event", json={**EVENT, "quantity": "5"}), 400, "VALIDATION_ERROR")


def test_trap_exists_without_the_override():
    # If this starts failing, FastAPI validates in JSON mode and the override is no longer needed.
    assert_error(trap_client.post("/plain", json={"starts_at": EVENT["starts_at"]}), 400, "VALIDATION_ERROR")
