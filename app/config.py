"""Every spec-dependent knob lives here. Change these to match SPEC.md."""

import os
from typing import Literal

# --- Validation strictness (see REQUIREMENTS.md for the decision log) ---
STRICT_TYPES: bool = True  # True: "5" is NOT accepted for an int field
EXTRA_FIELDS: Literal["ignore", "forbid"] = "ignore"  # unknown body fields

# --- Error responses ---
VALIDATION_ERROR_STATUS: int = 400  # bad JSON, missing or wrong-type fields

# Code for errors raised by the framework. Spec errors with their own code
# (409s etc.) come from ApiError, so they are not listed here.
ERROR_CODES: dict[int, str] = {
    400: "VALIDATION_ERROR",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    500: "INTERNAL_ERROR",
}


def error_body(code: str, message: str) -> dict:
    """The ONE place that defines the error JSON shape. Match SPEC's envelope here."""
    return {"error": {"code": code, "message": message}}


# --- Database ---
DB_PATH: str = os.environ.get("DB_PATH", "./data/app.db")
