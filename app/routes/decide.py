"""POST /decide: validate on arrival, then hand the event to its night's sequencer."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import pipeline
from app.errors import ApiError, error_response
from app.night import NIGHTS, accounts_of, open_night
from app.validate import validate

router = APIRouter()


@router.post("/decide")
async def decide(request: Request) -> JSONResponse:
    try:
        event = validate(await request.body(), accounts_of)
    except ApiError as err:  # D4: a 400 never waits, is never stored, takes no turn
        return error_response(err.status_code, err.code)
    night = NIGHTS.get(event["session_id"]) or open_night(event, pipeline.process)
    pipeline.on_arrival(night, event)  # starts compiling a ruleset now; never waits
    status, body = await night.sequencer.handle(event)
    return JSONResponse(status_code=status, content=body)
