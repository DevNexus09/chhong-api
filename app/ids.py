"""Path ids arrive as str and are converted here: a bad id is a 404 (when SPEC says so), never a 400/500."""

import re

from app.errors import ApiError

MAX_SQLITE_INT = 2**63 - 1  # sqlite3 raises OverflowError above this
DIGITS = re.compile(r"[0-9]+")  # use with fullmatch; \d would also match "٣"


def digits_to_int(raw: str) -> int:
    """A digit string as an int. Anything over 19 digits becomes MAX_SQLITE_INT + 1 (too large either way),
    so a 5000-digit id never hits Python's 4300-digit int() limit, which raises ValueError."""
    significant = raw.lstrip("0")
    return int(significant or "0") if len(significant) <= len(str(MAX_SQLITE_INT)) else MAX_SQLITE_INT + 1


def parse_id(raw: str, resource: str) -> int:
    """Returns the id as an int, or raises 404 before any DB query."""
    if DIGITS.fullmatch(raw) and 1 <= (value := digits_to_int(raw)) <= MAX_SQLITE_INT:
        return value
    raise ApiError(404, "NOT_FOUND", f"{resource} not found")
