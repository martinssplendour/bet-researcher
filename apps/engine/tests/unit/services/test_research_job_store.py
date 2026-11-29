"""Temporary research jobs are isolated by browser session and expire after the match."""

from datetime import UTC, datetime, timedelta

import pytest

from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.services.research_job_store import ResearchJobStatus, ResearchJobStore
from bet_researcher.services.research_models import (
    MatchResearchInput,
    MatchResearchReport,
    ResearchSelection,
)

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def make_match(*, kickoff: datetime | None = None) -> MatchResearchInput:
    return MatchResearchInput(
        client_match_id="arsenal-chelsea",
        fixture_id=123,
        home_team="Arsenal",
        away_team="Chelsea",
        kickoff=kickoff or NOW + timedelta(hours=2),
        selections=(ResearchSelection(prediction="Total goals over 2.5"),),
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_job_is_visible_only_to_its_browser_session() -> None:
    store = ResearchJobStore(clock=lambda: NOW)
    created = await store.create("session-a", make_match())

    assert await store.get("session-a", created.job_id) == created
    assert await store.get("session-b", created.job_id) is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_purge_removes_job_at_nominal_match_end() -> None:
    mutable_now = NOW
    store = ResearchJobStore(clock=lambda: mutable_now)
    created = await store.create("session-a", make_match())

    mutable_now = created.expires_at
    removed = await store.purge_expired()

    assert removed == (created.job_id,)
    assert await store.get("session-a", created.job_id) is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_undated_job_gets_short_provisional_retention() -> None:
    store = ResearchJobStore(clock=lambda: NOW)
    match = make_match()
    undated = MatchResearchInput(
        client_match_id=match.client_match_id,
        fixture_id=None,
        home_team=match.home_team,
        away_team=match.away_team,
        kickoff=None,
        selections=match.selections,
    )

    created = await store.create("session-a", undated)

    assert created.kickoff is None
    assert created.expires_at == NOW + timedelta(hours=24)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_refresh_can_delete_previous_job_before_creating_replacement() -> None:
    store = ResearchJobStore(clock=lambda: NOW)
    previous = await store.create("session-a", make_match())

    assert await store.delete("session-a", previous.job_id) is True
    assert await store.delete("session-a", previous.job_id) is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_completed_job_uses_the_provider_resolved_identity_and_expiry() -> None:
    store = ResearchJobStore(clock=lambda: NOW)
    created = await store.create("session-a", make_match())
    resolved_kickoff = NOW + timedelta(hours=5)
    goals = ExpectedGoals(home=1.5, away=1.0)
    report = MatchResearchReport(
        client_match_id=created.client_match_id,
        fixture_id=999,
        home_team="Arsenal FC",
        away_team="Chelsea FC",
        kickoff=resolved_kickoff,
        baseline_expected_goals=goals,
        expected_goals=goals,
        confidence="low",
        home_summary="Baseline retained.",
        away_summary="Baseline retained.",
        factors=(),
        evidence_facts=(),
        findings=(),
        search_suggestions_html=None,
        selections=(),
        joint_probability=0.5,
        joint_fair_odds=2.0,
        top_scorelines=(),
        model_version="test",
        calculated_at=NOW,
    )

    updated = await store.update(
        created.job_id,
        status=ResearchJobStatus.COMPLETE,
        report=report,
    )

    assert updated is not None
    assert updated.home_team == "Arsenal FC"
    assert updated.kickoff == resolved_kickoff
    assert updated.expires_at == resolved_kickoff + timedelta(hours=3)
