"""The goals-first service prices goal markets and attaches evidence explanations."""

import math
from datetime import UTC, datetime, timedelta

import pytest

from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.selections import Market, MatchPeriod, Selection
from bet_researcher.services.match_research_service import research_match
from bet_researcher.services.research_models import (
    ForecastFactor,
    GoalsAnalysis,
    MatchResearchInput,
    PredictionAssessment,
    ResearchSelection,
)


class FixedGoalsPipeline:
    async def analyze(self, match: MatchResearchInput, progress: object) -> GoalsAnalysis:
        del progress
        return GoalsAnalysis(
            baseline=ExpectedGoals(home=1.9, away=1.0),
            final=ExpectedGoals(home=2.1, away=0.8),
            confidence="medium",
            home_summary="Arsenal usually create the stronger scoring volume.",
            away_summary="Chelsea are expected to score about once or less.",
            analysis_summary=(
                "Arsenal have scored more regularly, while Chelsea have struggled for goals."
            ),
            factors=(ForecastFactor(label="Availability", effect=0.96, reason="One doubt."),),
            prediction_assessments=tuple(
                PredictionAssessment(
                    prediction=selection.prediction,
                    verdict="looks_likely",
                    confidence="medium",
                    explanation="The recent scoring pattern supports it.",
                    evidence_ids=("home.form",),
                )
                for selection in match.selections
            ),
            resolved_selections=match.selections,
            first_half_expected_goals=ExpectedGoals(home=0.9, away=0.35),
            second_half_expected_goals=ExpectedGoals(home=1.2, away=0.45),
            model_version="test-v1",
            resolved_fixture_id=99,
            resolved_home_team="Arsenal FC",
            resolved_away_team="Chelsea FC",
            resolved_kickoff=datetime(2026, 12, 3, 20, tzinfo=UTC),
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_research_match_returns_goals_scorelines_and_ai_prediction_checks() -> None:
    match = MatchResearchInput(
        client_match_id="match-1",
        fixture_id=10,
        home_team="Arsenal",
        away_team="Chelsea",
        kickoff=datetime.now(UTC) + timedelta(days=1),
        selections=(
            ResearchSelection(
                selection=Selection(Market.HOME_WIN),
                prediction="Arsenal to win",
                offered_odds=1.8,
            ),
            ResearchSelection(
                selection=Selection(
                    Market.TOTAL_OVER,
                    line=0.5,
                    period=MatchPeriod.FIRST_HALF,
                ),
                prediction="First half over 0.5 goals",
            ),
        ),
    )

    async def ignore_progress(stage: str, progress: int, message: str) -> None:
        del stage, progress, message

    report = await research_match(FixedGoalsPipeline(), match, ignore_progress)

    assert report.expected_goals == ExpectedGoals(home=2.1, away=0.8)
    assert report.baseline_expected_goals == ExpectedGoals(home=1.9, away=1.0)
    assert report.fixture_id == 99
    assert report.home_team == "Arsenal FC"
    assert report.away_team == "Chelsea FC"
    assert report.kickoff == datetime(2026, 12, 3, 20, tzinfo=UTC)
    assert report.analysis_summary.startswith("Arsenal have scored")
    assert len(report.selections) == 2
    assert report.selections[1].prediction == "First half over 0.5 goals"
    assert report.selections[1].verdict == "strong"
    assert report.selections[1].period is MatchPeriod.FIRST_HALF
    assert report.selections[1].probability == pytest.approx(1 - math.exp(-1.25))
    assert report.selections[1].explanation.startswith("The recent")
    assert report.joint_probability is not None
    assert 0 < report.joint_probability < report.selections[1].probability
    assert report.joint_fair_odds == pytest.approx(1 / report.joint_probability)
    assert report.top_scorelines[0].home_goals == 2
    assert report.top_scorelines[0].away_goals == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_research_match_without_predictions_still_returns_the_full_forecast() -> None:
    match = MatchResearchInput(
        client_match_id="match-without-picks",
        fixture_id=None,
        home_team="Arsenal",
        away_team="Chelsea",
        kickoff=None,
        selections=(),
    )

    async def ignore_progress(stage: str, progress: int, message: str) -> None:
        del stage, progress, message

    report = await research_match(FixedGoalsPipeline(), match, ignore_progress)

    assert report.expected_goals == ExpectedGoals(home=2.1, away=0.8)
    assert report.analysis_summary.startswith("Arsenal have scored")
    assert report.selections == ()
    assert report.joint_probability is None
    assert report.joint_fair_odds is None
    assert report.top_scorelines


@pytest.mark.unit
@pytest.mark.asyncio
async def test_one_full_time_market_has_one_consistent_probability() -> None:
    match = MatchResearchInput(
        client_match_id="one-pick",
        fixture_id=10,
        home_team="Arsenal",
        away_team="Chelsea",
        kickoff=datetime.now(UTC) + timedelta(days=1),
        selections=(ResearchSelection(selection=Selection(Market.HOME_WIN)),),
    )

    async def ignore_progress(stage: str, progress: int, message: str) -> None:
        del stage, progress, message

    report = await research_match(FixedGoalsPipeline(), match, ignore_progress)

    assert report.selections[0].probability is not None
    assert report.joint_probability == pytest.approx(report.selections[0].probability)
    assert report.joint_fair_odds == pytest.approx(report.selections[0].fair_odds)
