from datetime import UTC, datetime

import pytest

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.integrations.api_football_analysis_models import (
    ApiStandings,
    ApiTeamStatistics,
)
from bet_researcher.integrations.api_football_models import ApiFixture
from bet_researcher.services.statistical_fact_sheet import build_statistical_fact_sheet

pytestmark = pytest.mark.unit


def _fixture() -> ApiFixture:
    return ApiFixture.model_validate(
        {
            "fixture": {
                "id": 900,
                "date": "2026-12-01T20:00:00+00:00",
                "status": {"short": "NS"},
            },
            "league": {"id": 39, "season": 2026},
            "teams": {
                "home": {"id": 42, "name": "Arsenal"},
                "away": {"id": 49, "name": "Chelsea"},
            },
            "goals": {"home": None, "away": None},
        }
    )


def _statistics(team_id: int, name: str) -> ApiTeamStatistics:
    return ApiTeamStatistics.model_validate(
        {
            "league": {"id": 39, "season": 2026},
            "team": {"id": team_id, "name": name},
            "fixtures": {
                "played": {"home": 5, "away": 5, "total": 10},
                "wins": {"home": 3, "away": 3, "total": 6},
                "draws": {"home": 1, "away": 1, "total": 2},
                "loses": {"home": 1, "away": 1, "total": 2},
            },
            "goals": {
                "for": {
                    "total": {"home": 10, "away": 8, "total": 18},
                    "average": {"home": "2.0", "away": "1.6", "total": "1.8"},
                },
                "against": {
                    "total": {"home": 4, "away": 6, "total": 10},
                    "average": {"home": "0.8", "away": "1.2", "total": "1.0"},
                },
            },
        }
    )


def _standings() -> tuple[ApiStandings, ...]:
    entries = [
        {
            "rank": rank,
            "team": {"id": team_id, "name": name},
            "points": 30 - rank,
            "goalsDiff": 10 - rank,
            "group": "Premier League",
        }
        for rank, team_id, name in (
            (1, 42, "Arsenal"),
            (2, 49, "Chelsea"),
            (3, 50, "Team 50"),
            (4, 51, "Team 51"),
        )
    ]
    return (
        ApiStandings.model_validate({"league": {"id": 39, "season": 2026, "standings": [entries]}}),
    )


def _match(
    fixture_id: int,
    season: int,
    home_team_id: int,
    away_team_id: int,
    home_goals: int,
    away_goals: int,
) -> MatchRecord:
    return MatchRecord(
        fixture_id=fixture_id,
        kickoff=datetime(season, 10, fixture_id, tzinfo=UTC),
        season=season,
        competition_id=39,
        home_team_id=home_team_id,
        away_team_id=away_team_id,
        home_goals=home_goals,
        away_goals=away_goals,
    )


def test_builds_code_only_expected_goals_handoff() -> None:
    history = (
        _match(1, 2025, 42, 50, 2, 0),
        _match(2, 2025, 51, 49, 1, 1),
        _match(3, 2026, 42, 51, 3, 1),
        _match(4, 2026, 50, 49, 0, 2),
    )

    sheet = build_statistical_fact_sheet(
        fixture=_fixture(),
        historical_matches=history,
        standings=_standings(),
        home_statistics=_statistics(42, "Arsenal"),
        away_statistics=_statistics(49, "Chelsea"),
        injuries=(),
        head_to_head=(),
        odds=(),
    )

    assert sheet.fixture_id == 900
    assert sheet.home.standing is not None
    assert sheet.home.standing.rank == 1
    assert len(sheet.home.history) == 2
    assert len(sheet.away.history) == 2
    assert sheet.baseline_expected_goals.home > 0
    assert sheet.baseline_expected_goals.away > 0
