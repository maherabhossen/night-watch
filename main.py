"""FastAPI entry point for Night Watch."""

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from state import SESSIONS, create_session
from validation import RequestValidationError, validate_event
from ordering import (
    SequencingError,
    process_in_order,
    process_session_start_duplicate,
)


app = FastAPI(
    title="Night Watch",
    description="Banking Fraud Detection Engine",
    version="1.0.0",
)


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post(
    "/decide",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object"}}},
        }
    },
)
async def decide(request: Request):
    raw_body = await request.body()
    try:
        event = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})

    try:
        validate_event(event, SESSIONS)
    except RequestValidationError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error_code},
        )

    if event["type"] == "SESSION_START":
        # create_session is protected by SESSIONS_LOCK. If seq 1 was already
        # accepted, the stored response is replayed only for an identical body.
        session = await run_in_threadpool(create_session, event)
        try:
            response = await run_in_threadpool(
                process_session_start_duplicate,
                session,
                event,
            )
        except SequencingError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": exc.error_code},
            )

        if response.get("error") == "COMPILATION_FAILED":
            return JSONResponse(status_code=422, content=response)
        return response

    session = SESSIONS[event["session_id"]]
    try:
        # This may wait for the configured gap timeout. Run it outside the
        # event loop so other requests can deliver the missing lower seq.
        response = await run_in_threadpool(process_in_order, session, event)
    except SequencingError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error_code},
        )

    if response.get("error") == "COMPILATION_FAILED":
        return JSONResponse(status_code=422, content=response)

    return response
