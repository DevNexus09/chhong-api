"""Strict/lax model overrides, tested in-process on a throwaway app.

Error-body, malformed-JSON and 500 checks live in test_live.py.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.errors import register_error_handlers
from app.models.example import ExampleLaxModel, ExampleStrictModel
from tests.helpers import assert_error

app = FastAPI()
register_error_handlers(app)


@app.post("/echo")
def echo(payload: ExampleStrictModel) -> ExampleStrictModel:
    return payload


@app.post("/echo-lax")
def echo_lax(payload: ExampleLaxModel) -> ExampleLaxModel:
    return payload


client = TestClient(app, raise_server_exceptions=False)


def test_strict_field_rejects_numeric_string():
    assert_error(client.post("/echo", json={"quantity": "5"}), 400, "VALIDATION_ERROR")


def test_lax_field_in_strict_model_accepts_numeric_string():
    response = client.post("/echo", json={"quantity": 5, "page": "2"})
    assert response.status_code == 200
    assert response.json() == {"quantity": 5, "page": 2}


def test_lax_model_accepts_numeric_string_over_http():
    response = client.post("/echo-lax", json={"age": "5", "count": 3})
    assert response.status_code == 200
    assert response.json() == {"age": 5, "count": 3}


def test_strict_field_in_lax_model_rejects_numeric_string_over_http():
    assert_error(client.post("/echo-lax", json={"age": 5, "count": "3"}), 400, "VALIDATION_ERROR")


def test_lax_model_coerces_and_strict_field_inside_it_does_not():
    assert ExampleLaxModel(age="30", count=3).age == 30
    with pytest.raises(ValidationError):
        ExampleLaxModel(age=30, count="3")
