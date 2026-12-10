"""Reference only: copy these patterns, then delete this file once real models exist.

Not wired to any route. tests/test_models.py uses it to prove the overrides work.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from app.models.base import ContestModel


class ExampleStrictModel(ContestModel):
    # Follows STRICT_TYPES (True): 5 is accepted, "5" gives a 400.
    quantity: int
    # Lax field inside a strict model: "2" is accepted and becomes 2.
    page: Annotated[int, Field(strict=False)] = 1


class ExampleLaxModel(ContestModel):
    model_config = ConfigDict(strict=False)  # this model only; extra= is still inherited

    # Lax: "30" is accepted and becomes 30.
    age: int
    # Strict field inside a lax model: "3" gives a 400.
    count: Annotated[int, Field(strict=True)]


class ExampleEventModel(ContestModel):
    # Strict-mode trap fix: FastAPI hands strict mode a str, so datetime must be lax.
    starts_at: Annotated[datetime, Field(strict=False)]
    # Literal (not Enum) passes strict mode: it is a plain value comparison.
    status: Literal["active", "inactive"]
    # Follows STRICT_TYPES: "5" still gives a 400.
    quantity: int
