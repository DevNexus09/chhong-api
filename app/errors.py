"""All error responses go through error_response(), so every one has the same shape."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import ERROR_CODES, error_body

logger = logging.getLogger("uvicorn.error")


class ApiError(Exception):
    """A spec error in one line: raise ApiError(400, "MISSING_FIELD")."""

    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def error_response(status_code: int, code: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=error_body(code), headers=headers)


async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code)


async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # No route uses a Pydantic body model; kept so nothing can ever answer 422.
    return error_response(400, "MALFORMED_JSON")


async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # 404 unknown route, 405 wrong method (keeps its Allow header).
    return error_response(exc.status_code, ERROR_CODES.get(exc.status_code, ERROR_CODES[500]), exc.headers)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return error_response(500, ERROR_CODES[500])  # never leak the traceback


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
