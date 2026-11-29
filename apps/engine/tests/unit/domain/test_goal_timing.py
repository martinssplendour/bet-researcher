from datetime import UTC, datetime

import pytest

from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.goal_timing import (
    GoalEventHistory,
    HistoricalGoalEvent,
    build_goal_timing_profile,
    split_expected_goals,
)
from bet_researcher.domain.history_window import WeightedMatch, WindowTier
from bet_researcher.domain.match_record import MatchRecord

pytestmark = pytest.mark.unit


def _weighted(
    fixture_id: int,
    home_team_id: int,
    away_team_id: int,
    home_goals: int,
    away_goals: int,
) -> WeightedMatch:
    return WeightedMatch(
        match=MatchRecord(
            fixture_id=fixture_id,
            kickoff=datetime(2026, 10, fixture_id % 20 + 1, tzinfo=UTC),
            season=2026,
            competition_id=39,
            home_team_id=home_team_id,
            away_team_id=away_team_id,
            home_goals=home_goals,
            away_goals=away_goals,
        ),
        tier=WindowTier.CURRENT_SEASON_THIS_COMPETITION,
        weight=1.0,
    )


def test_profile_uses_only_complete_timelines_and_reads_added_time_as_first_half() -> None:
    home_history = (
        _weighted(101, 1, 11, 2, 1),
        _weighted(102, 12, 1, 2, 1),  # deliberately incomplete and excluded
    )
    away_history = (_weighted(201, 13, 2, 1, 2),)
    events = GoalEventHistory(
        fixture_ids=frozenset({101, 102, 201}),
        goals=(
            HistoricalGoalEvent(101, 1, 10),
            HistoricalGoalEvent(101, 11, 45, 3),
            HistoricalGoalEvent(101, 1, 70),
            HistoricalGoalEvent(102, 12, 20),  # score says 2-1, so one event is incomplete
            HistoricalGoalEvent(201, 13, 15),
            HistoricalGoalEvent(201, 2, 35),
            HistoricalGoalEvent(201, 2, 80),
        ),
    )

    profile = build_goal_timing_profile(
        home_team_id=1,
        away_team_id=2,
        home_history=home_history,
        away_history=away_history,
        events=events,
    )

    assert profile.home.matches == 1
    assert profile.away.matches == 1
    assert profile.home.first_half_goal_matches == 1
    assert profile.home.first_half_scored_matches == 1
    assert profile.away.first_half_scored_matches == 1
    assert 0 < profile.home_expected_first_half_share < 1
    assert 0 < profile.away_expected_first_half_share < 1


def test_period_split_preserves_each_teams_full_match_goal_estimate() -> None:
    expected = ExpectedGoals(home=2.15, away=0.85)

    periods = split_expected_goals(expected, None)

    assert periods.first_half.home + periods.second_half.home == pytest.approx(expected.home)
    assert periods.first_half.away + periods.second_half.away == pytest.approx(expected.away)
    assert periods.first_half.home == pytest.approx(expected.home * 0.45)
    assert periods.first_half.away == pytest.approx(expected.away * 0.45)
