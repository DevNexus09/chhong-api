"""All error responses go through error_response(), so every one has the same shape."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import ERROR_CODES, VALIDATION_ERROR_STATUS, error_body

logger = logging.getLogger("uvicorn.error")


class ApiError(Exception):
    """A spec error raised in one line: raise ApiError(409, "ALREADY_EXISTS", "Item already exists")."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_response(status_code: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=error_body(code, message or code), headers=headers)


async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message)


async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Report the first problem only, e.g. "body.quantity: Input should be a valid integer".
    # Location and message only: the rejected input value is never echoed back.
    first = exc.errors()[0]
    location = ".".join(str(part) for part in first["loc"])
    code = ERROR_CODES[VALIDATION_ERROR_STATUS]
    return error_response(VALIDATION_ERROR_STATUS, code, f"{location}: {first['msg']}")


async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # 404 unknown route, 405 wrong method (keeps its Allow header).
    code = ERROR_CODES.get(exc.status_code, ERROR_CODES[500])
    return error_response(exc.status_code, code, str(exc.detail), exc.headers)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return error_response(500, ERROR_CODES[500], "Internal server error")  # never leak the traceback


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
