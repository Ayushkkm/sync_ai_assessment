"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from psycopg_pool import ConnectionPool

from app.auth import require_feed_identity, require_reader_identity
from app.config import TokenIdentity, get_settings
from app.db import create_pool
from app.models import AnswerOut, AnswerRequest, EventIn, EventOut
from app.service import (
    ConflictError,
    UnsupportedQuestionError,
    answer_question,
    ingest_event,
)

logger = logging.getLogger("synq_pilot")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.load_token_map()
    pool = create_pool(settings.database_url)
    app.state.pool = pool
    try:
        yield
    finally:
        pool.close()


app = FastAPI(title="Synq AI Procurement Pilot", version="1.0.0", lifespan=lifespan)


def get_pool(request: Request) -> ConnectionPool:
    return request.app.state.pool


@app.get("/")
def root() -> dict[str, str]:
    """Service discovery summary for the root URL."""
    return {
        "service": "Synq AI Procurement Pilot",
        "status": "ok",
        "ready": "/ready",
        "docs": "/docs",
    }


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check."""
    return {"status": "ok"}


@app.get("/ready")
def ready(pool: ConnectionPool = Depends(get_pool)) -> JSONResponse:
    """Readiness check verifying Postgres connectivity."""
    try:
        with pool.connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "ready"})
    except Exception:
        logger.exception("Readiness check failed")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready"},
        )


@app.post("/events", response_model=EventOut, status_code=status.HTTP_200_OK)
async def post_events(
    request: Request,
    identity: TokenIdentity = Depends(require_feed_identity),
    pool: ConnectionPool = Depends(get_pool),
) -> EventOut:
    """Ingest a single document event for the authenticated feed company."""
    try:
        raw_payload: Any = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed JSON body",
        ) from exc

    if not isinstance(raw_payload, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Request body must be a JSON object",
        )

    try:
        event = EventIn.model_validate(raw_payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(include_context=False),
        ) from exc

    try:
        with pool.connection() as conn:
            result = ingest_event(conn, identity.company_id, raw_payload, event)
    except ConflictError as exc:
        logger.info(
            "event_conflict company=%s identity=%s event_id=%s document_id=%s revision=%s",
            identity.company_id,
            identity.identity,
            event.event_id,
            event.document_id,
            event.revision,
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    logger.info(
        "event_ingested company=%s identity=%s event_id=%s document_id=%s revision=%s outcome=%s",
        identity.company_id,
        identity.identity,
        result.event_id,
        result.document_id,
        result.revision,
        result.status,
    )
    return result


@app.post("/answers", response_model=AnswerOut, status_code=status.HTTP_200_OK)
def post_answers(
    body: AnswerRequest,
    identity: TokenIdentity = Depends(require_reader_identity),
    pool: ConnectionPool = Depends(get_pool),
) -> AnswerOut:
    """Answer a structured procurement question for the authenticated reader's company."""
    try:
        with pool.connection() as conn:
            result = answer_question(conn, identity.company_id, identity.role, body)
    except UnsupportedQuestionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    logger.info(
        "question_answered company=%s role=%s status=%s citations=%d",
        identity.company_id,
        identity.role,
        result.status,
        len(result.citations),
    )
    return result
