"""Process-local, non-persistent storage for short-lived research jobs."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import uuid4

from bet_researcher.core.errors import DomainError
from bet_researcher.services.research_models import MatchResearchInput, MatchResearchReport

NOMINAL_MATCH_DURATION = timedelta(hours=3)
UNRESOLVED_JOB_RETENTION = timedelta(hours=24)
MAX_EVENT_HISTORY = 100


class ResearchJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ResearchEvent:
    sequence: int
    event_type: str
    stage: str
    progress: int
    message: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ResearchJobSnapshot:
    job_id: str
    client_match_id: str
    home_team: str
    away_team: str
    kickoff: datetime | None
    status: ResearchJobStatus
    stage: str
    progress: int
    message: str
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    report: MatchResearchReport | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class _StoredJob:
    session_id: str
    snapshot: ResearchJobSnapshot
    events: tuple[ResearchEvent, ...]


class ResearchJobStore:
    """Session-isolated jobs that disappear automatically after their match."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._jobs: dict[str, _StoredJob] = {}
        self._lock = asyncio.Lock()

    async def create(self, session_id: str, match: MatchResearchInput) -> ResearchJobSnapshot:
        now = self._now()
        expires_at = (
            match.kickoff + NOMINAL_MATCH_DURATION
            if match.kickoff is not None
            else now + UNRESOLVED_JOB_RETENTION
        )
        if match.kickoff is not None and expires_at <= now:
            raise DomainError("Research cannot be created after the match has ended.")
        job_id = str(uuid4())
        snapshot = ResearchJobSnapshot(
            job_id=job_id,
            client_match_id=match.client_match_id,
            home_team=match.home_team,
            away_team=match.away_team,
            kickoff=match.kickoff,
            status=ResearchJobStatus.QUEUED,
            stage="queued",
            progress=0,
            message="Waiting to start research.",
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )
        event = self._event(snapshot, "created")
        async with self._lock:
            self._jobs[job_id] = _StoredJob(session_id, snapshot, (event,))
        return snapshot

    async def get(self, session_id: str, job_id: str) -> ResearchJobSnapshot | None:
        await self.purge_expired()
        async with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.session_id != session_id:
                return None
            return stored.snapshot

    async def events_after(
        self, session_id: str, job_id: str, sequence: int
    ) -> tuple[ResearchEvent, ...] | None:
        await self.purge_expired()
        async with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.session_id != session_id:
                return None
            return tuple(event for event in stored.events if event.sequence > sequence)

    async def update(
        self,
        job_id: str,
        *,
        status: ResearchJobStatus | None = None,
        stage: str | None = None,
        progress: int | None = None,
        message: str | None = None,
        report: MatchResearchReport | None = None,
        error: str | None = None,
        event_type: str = "progress",
    ) -> ResearchJobSnapshot | None:
        now = self._now()
        async with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.snapshot.expires_at <= now:
                self._jobs.pop(job_id, None)
                return None
            current = stored.snapshot
            resolved_expiry = (
                report.kickoff + NOMINAL_MATCH_DURATION
                if report is not None
                else current.expires_at
            )
            snapshot = replace(
                current,
                home_team=report.home_team if report is not None else current.home_team,
                away_team=report.away_team if report is not None else current.away_team,
                kickoff=report.kickoff if report is not None else current.kickoff,
                expires_at=resolved_expiry,
                status=status or current.status,
                stage=stage or current.stage,
                progress=current.progress if progress is None else progress,
                message=message or current.message,
                updated_at=now,
                report=report if report is not None else current.report,
                error=error,
            )
            events = (*stored.events, self._event(snapshot, event_type))[-MAX_EVENT_HISTORY:]
            self._jobs[job_id] = replace(stored, snapshot=snapshot, events=events)
            return snapshot

    async def delete(self, session_id: str, job_id: str) -> bool:
        async with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.session_id != session_id:
                return False
            del self._jobs[job_id]
            return True

    async def purge_expired(self) -> tuple[str, ...]:
        now = self._now()
        async with self._lock:
            expired = tuple(
                job_id for job_id, stored in self._jobs.items() if stored.snapshot.expires_at <= now
            )
            for job_id in expired:
                del self._jobs[job_id]
            return expired

    def _event(self, snapshot: ResearchJobSnapshot, event_type: str) -> ResearchEvent:
        stored = self._jobs.get(snapshot.job_id)
        sequence = 1 if stored is None else stored.events[-1].sequence + 1
        return ResearchEvent(
            sequence=sequence,
            event_type=event_type,
            stage=snapshot.stage,
            progress=snapshot.progress,
            message=snapshot.message,
            created_at=snapshot.updated_at,
        )

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            raise RuntimeError("Research job clocks must be timezone-aware.")
        return now
