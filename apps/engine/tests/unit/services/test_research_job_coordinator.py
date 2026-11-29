import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from bet_researcher.core.errors import IntegrationError
from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.selections import Market, Selection
from bet_researcher.services.research_job_coordinator import ResearchJobCoordinator
from bet_researcher.services.research_job_store import ResearchJobSnapshot, ResearchJobStatus
from bet_researcher.services.research_models import (
    GoalsAnalysis,
    MatchResearchInput,
    ResearchSelection,
)

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


def _match(client_match_id: str = "ticket-match-1") -> MatchResearchInput:
    return MatchResearchInput(
        client_match_id=client_match_id,
        fixture_id=None,
        home_team="Paderborn",
        away_team="Schalke",
        kickoff=datetime.now(UTC) + timedelta(days=1),
        selections=(ResearchSelection(Selection(Market.BOTH_SCORE_YES)),),
    )


class FailedBatchPreparationPipeline:
    async def prepare(self, matches: tuple[MatchResearchInput, ...]) -> None:
        del matches
        raise IntegrationError("One unrelated ticket row could not be resolved.")

    async def analyze(self, match: MatchResearchInput, progress: object) -> GoalsAnalysis:
        del match, progress
        return GoalsAnalysis(
            baseline=ExpectedGoals(home=1.4, away=1.2),
            final=ExpectedGoals(home=1.4, away=1.2),
            confidence="medium",
            home_summary="Home summary.",
            away_summary="Away summary.",
            model_version="test",
        )


class FailedMatchPipeline:
    async def analyze(self, match: MatchResearchInput, progress: object) -> GoalsAnalysis:
        del match, progress
        raise IntegrationError("Could not resolve Paderborn v Schalke in API-Football.")


class SequentialProbePipeline:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.active = 0
        self.highest_active = 0
        self.release_first = asyncio.Event()

    async def analyze(self, match: MatchResearchInput, progress: object) -> GoalsAnalysis:
        del progress
        self.started.append(match.client_match_id)
        self.active += 1
        self.highest_active = max(self.highest_active, self.active)
        try:
            if match.client_match_id == "first":
                await self.release_first.wait()
            return GoalsAnalysis(
                baseline=ExpectedGoals(home=1.4, away=1.2),
                final=ExpectedGoals(home=1.4, away=1.2),
                confidence="medium",
                home_summary="Home summary.",
                away_summary="Away summary.",
                model_version="test",
            )
        finally:
            self.active -= 1


async def _wait_for_terminal(
    coordinator: ResearchJobCoordinator, session_id: str, job_id: str
) -> ResearchJobSnapshot:
    for _ in range(50):
        snapshot = await coordinator.store.get(session_id, job_id)
        if snapshot is not None and snapshot.status in {
            ResearchJobStatus.COMPLETE,
            ResearchJobStatus.FAILED,
        }:
            return snapshot
        await asyncio.sleep(0.01)
    raise AssertionError("Research job did not reach a terminal state.")


async def test_failed_batch_preparation_does_not_fail_an_individual_match() -> None:
    coordinator = ResearchJobCoordinator(FailedBatchPreparationPipeline())
    session_id = "session-12345678"
    try:
        jobs = await coordinator.submit_many(session_id, (_match(),))
        snapshot = await _wait_for_terminal(coordinator, session_id, jobs[0].job_id)
    finally:
        await coordinator.close()

    assert snapshot.status is ResearchJobStatus.COMPLETE
    assert snapshot.report is not None


async def test_expected_integration_failure_is_shown_to_the_user() -> None:
    coordinator = ResearchJobCoordinator(FailedMatchPipeline())
    session_id = "session-12345678"
    try:
        jobs = await coordinator.submit_many(session_id, (_match(),))
        snapshot = await _wait_for_terminal(coordinator, session_id, jobs[0].job_id)
    finally:
        await coordinator.close()

    assert snapshot.status is ResearchJobStatus.FAILED
    assert snapshot.error == "Could not resolve Paderborn v Schalke in API-Football."


async def test_matches_are_researched_one_at_a_time_in_submission_order() -> None:
    pipeline = SequentialProbePipeline()
    coordinator = ResearchJobCoordinator(pipeline)
    session_id = "session-sequential"
    try:
        jobs = await coordinator.submit_many(session_id, (_match("first"), _match("second")))

        for _ in range(50):
            if pipeline.started:
                break
            await asyncio.sleep(0.01)

        second = await coordinator.store.get(session_id, jobs[1].job_id)
        assert pipeline.started == ["first"]
        assert second is not None
        assert second.status is ResearchJobStatus.QUEUED

        pipeline.release_first.set()
        await _wait_for_terminal(coordinator, session_id, jobs[0].job_id)
        await _wait_for_terminal(coordinator, session_id, jobs[1].job_id)
    finally:
        await coordinator.close()

    assert pipeline.started == ["first", "second"]
    assert pipeline.highest_active == 1
