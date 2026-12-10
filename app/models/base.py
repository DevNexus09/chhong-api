from pydantic import BaseModel, ConfigDict

from app.config import EXTRA_FIELDS, STRICT_TYPES


class ContestModel(BaseModel):
    """Base for every REQUEST model. Strictness comes from app/config.py.

    Gotcha: FastAPI validates the parsed body in Python mode, so with
    strict=True a JSON string is rejected for Enum, datetime, date, UUID and
    Decimal fields. Give those fields Field(strict=False), or use Literal[...]
    instead of Enum.
    """

    # str_strip_whitespace: strings are trimmed before length checks and storage.
    model_config = ConfigDict(strict=STRICT_TYPES, extra=EXTRA_FIELDS, str_strip_whitespace=True)
