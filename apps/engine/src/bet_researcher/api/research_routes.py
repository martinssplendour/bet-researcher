"""Thin HTTP routes for session-isolated match research jobs."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse

from bet_researcher.api.schemas import (
    ResearchBatchRequest,
    ResearchBatchResponse,
    ResearchEventResponse,
    ResearchJobResponse,
)
from bet_researcher.core.errors import DomainError
from bet_researcher.services.research_job_coordinator import ResearchJobCoordinator
from bet_researcher.services.research_job_store import ResearchJobStatus

router = APIRouter(prefix="/v1/research", tags=["research"])
SessionHeader = Annotated[str, Header(alias="X-Research-Session", min_length=8, max_length=100)]
TERMINAL_STATUSES = frozenset({ResearchJobStatus.COMPLETE, ResearchJobStatus.FAILED})
EVENT_POLL_SECONDS = 0.25
HEARTBEAT_POLLS = 60


def _coordinator(request: Request) -> ResearchJobCoordinator:
    coordinator: ResearchJobCoordinator = request.app.state.research_coordinator
    return coordinator


@router.post("/jobs", response_model=ResearchBatchResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_research_jobs(
    payload: ResearchBatchRequest,
    request: Request,
    session_id: SessionHeader,
) -> ResearchBatchResponse:
    coordinator = _coordinator(request)
    for job_id in payload.replace_job_ids:
        await coordinator.delete(session_id, job_id)
    try:
        jobs = await coordinator.submit_many(
            session_id,
            tuple(match.to_domain() for match in payload.matches),
        )
    except (DomainError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    return ResearchBatchResponse(
        jobs=tuple(ResearchJobResponse.model_validate(job) for job in jobs)
    )


@router.get("/jobs/{job_id}", response_model=ResearchJobResponse)
async def get_research_job(
    job_id: str,
    request: Request,
    session_id: SessionHeader,
) -> ResearchJobResponse:
    snapshot = await _coordinator(request).store.get(session_id, job_id)
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found.")
    return ResearchJobResponse.model_validate(snapshot)


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_research_job(
    job_id: str,
    request: Request,
    session_id: SessionHeader,
) -> Response:
    if not await _coordinator(request).delete(session_id, job_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/jobs/{job_id}/events")
async def stream_research_events(
    job_id: str,
    request: Request,
    session_id: SessionHeader,
) -> StreamingResponse:
    coordinator = _coordinator(request)
    if await coordinator.store.get(session_id, job_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found.")

    async def event_stream() -> AsyncIterator[str]:
        cursor = 0
        idle_polls = 0
        while not await request.is_disconnected():
            events = await coordinator.store.events_after(session_id, job_id, cursor)
            if events is None:
                yield _sse("expired", {"message": "Research expired after the match."})
                return
            if events:
                idle_polls = 0
                for event in events:
                    cursor = event.sequence
                    body = ResearchEventResponse.model_validate(event).model_dump(mode="json")
                    yield _sse(event.event_type, body, event_id=event.sequence)
                snapshot = await coordinator.store.get(session_id, job_id)
                if snapshot is None or snapshot.status in TERMINAL_STATUSES:
                    return
            else:
                idle_polls += 1
                if idle_polls >= HEARTBEAT_POLLS:
                    idle_polls = 0
                    yield ": heartbeat\n\n"
            await asyncio.sleep(EVENT_POLL_SECONDS)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _sse(event: str, body: object, *, event_id: int | None = None) -> str:
    identifier = "" if event_id is None else f"id: {event_id}\n"
    return f"{identifier}event: {event}\ndata: {json.dumps(body, separators=(',', ':'))}\n\n"
