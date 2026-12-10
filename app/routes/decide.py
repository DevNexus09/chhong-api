"""POST /decide: validate on arrival, then hand the event to its night's sequencer."""

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import pipeline
from app.errors import ApiError, error_response
from app.night import NIGHTS, accounts_of, open_night
from app.validate import validate

router = APIRouter()
logger = logging.getLogger("uvicorn.error")


@router.post("/decide")
async def decide(request: Request) -> JSONResponse:
    raw = await request.body()
    try:
        event = validate(raw, accounts_of)
    except ApiError as err:  # D4: a 400 never waits, is never stored, takes no turn
        return error_response(err.status_code, err.code)
    except Exception:  # a validator bug on odd input: still a JSON 400, never a 500
        logger.exception("validation crashed")
        return error_response(400, "INVALID_FIELD")
    try:
        night = NIGHTS.get(event["session_id"]) or open_night(event, pipeline.process)
        pipeline.on_arrival(night, event)  # starts compiling a ruleset now; never waits
        status, body = await night.sequencer.handle(event)
    except Exception:  # the sequencer resolves crashed events itself; this is the last net
        logger.exception("decide crashed: session %s seq %s", event.get("session_id"), event.get("seq"))
        return error_response(500, "INTERNAL_ERROR")
    return JSONResponse(status_code=status, content=body)
