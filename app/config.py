"""Error shape and framework error codes (SPEC Problem Statement §8.4)."""

# Codes for errors raised by the framework itself (unknown route, wrong method,
# crash). Spec errors (400/409 on /decide) come from ApiError with their own code.
ERROR_CODES: dict[int, str] = {
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    500: "INTERNAL_ERROR",
}


def error_body(code: str) -> dict:
    """The ONE place that defines the error JSON shape: {"error": "<CODE>"}."""
    return {"error": code}
