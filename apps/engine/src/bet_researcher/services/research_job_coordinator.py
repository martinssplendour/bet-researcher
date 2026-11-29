"""Run match research sequentially and keep only short-lived process memory."""

import asyncio
import logging
from functools import partial

from bet_researcher.core.errors import DomainError, IntegrationError
from bet_researcher.services.match_research_service import research_match
from bet_researcher.services.research_job_store import (
    ResearchJobSnapshot,
    ResearchJobStatus,
    ResearchJobStore,
)
from bet_researcher.services.research_models import (
    GoalsAnalysis,
    GoalsAnalysisPipeline,
    MatchResearchInput,
    ProgressReporter,
)

LOGGER = logging.getLogger(__name__)
DEFAULT_CLEANUP_INTERVAL_SECONDS = 60.0


class UnavailableGoalsPipeline:
    """Safe default until the Phase 2 implementation is injected at application startup."""

    async def analyze(self, match: MatchResearchInput, progress: ProgressReporter) -> GoalsAnalysis:
        del match, progress
        raise IntegrationError("The Phase 2 goals analysis pipeline is not connected yet.")


class ResearchJobCoordinator:
    def __init__(
        self,
        pipeline: GoalsAnalysisPipeline,
        *,
        store: ResearchJobStore | None = None,
        cleanup_interval_seconds: float = DEFAULT_CLEANUP_INTERVAL_SECONDS,
    ) -> None:
        self.store = store or ResearchJobStore()
        self._pipeline = pipeline
        self._cleanup_interval_seconds = cleanup_interval_seconds
        self._research_lock = asyncio.Lock()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cleanup_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def close(self) -> None:
        tasks = tuple(self._tasks.values())
        if self._cleanup_task is not None:
            tasks = (*tasks, self._cleanup_task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._cleanup_task = None

    async def submit_many(
        self, session_id: str, matches: tuple[MatchResearchInput, ...]
    ) -> tuple[ResearchJobSnapshot, ...]:
        snapshots: list[ResearchJobSnapshot] = []
        for match in matches:
            snapshot = await self.store.create(session_id, match)
            task = asyncio.create_task(self._run(snapshot.job_id, match))
            self._tasks[snapshot.job_id] = task
            task.add_done_callback(partial(self._forget_task, job_id=snapshot.job_id))
            snapshots.append(snapshot)
        return tuple(snapshots)

    async def delete(self, session_id: str, job_id: str) -> bool:
        removed = await self.store.delete(session_id, job_id)
        if removed and (task := self._tasks.pop(job_id, None)) is not None:
            task.cancel()
        return removed

    async def _run(
        self,
        job_id: str,
        match: MatchResearchInput,
    ) -> None:
        async with self._research_lock:
            await self._run_one(job_id, match)

    async def _run_one(
        self,
        job_id: str,
        match: MatchResearchInput,
    ) -> None:
        try:
            await self.store.update(
                job_id,
                status=ResearchJobStatus.RUNNING,
                stage="starting",
                progress=5,
                message="Starting match research.",
            )

            async def report_progress(stage: str, progress: int, message: str) -> None:
                await self.store.update(
                    job_id,
                    stage=stage,
                    progress=max(5, min(progress, 99)),
                    message=message,
                )

            report = await research_match(self._pipeline, match, report_progress)
            await self.store.update(
                job_id,
                status=ResearchJobStatus.COMPLETE,
                stage="complete",
                progress=100,
                message="Research complete.",
                report=report,
                event_type="complete",
            )
        except asyncio.CancelledError:
            raise
        except (DomainError, IntegrationError) as error:
            LOGGER.exception("Match research failed for job %s", job_id)
            await self.store.update(
                job_id,
                status=ResearchJobStatus.FAILED,
                stage="failed",
                progress=100,
                message="Research could not be completed.",
                error=str(error),
                event_type="failed",
            )
        except Exception:
            LOGGER.exception("Match research failed for job %s", job_id)
            await self.store.update(
                job_id,
                status=ResearchJobStatus.FAILED,
                stage="failed",
                progress=100,
                message="Research could not be completed.",
                error="Research could not be completed. Try refreshing this match.",
                event_type="failed",
            )

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(self._cleanup_interval_seconds)
            for job_id in await self.store.purge_expired():
                if (task := self._tasks.pop(job_id, None)) is not None:
                    task.cancel()

    def _forget_task(self, task: asyncio.Task[None], *, job_id: str) -> None:
        del task
        self._tasks.pop(job_id, None)
