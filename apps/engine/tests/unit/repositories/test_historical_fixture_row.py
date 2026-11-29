from datetime import UTC, datetime

import pytest

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.repositories.historical_fixture_row import HistoricalFixtureRow

pytestmark = pytest.mark.unit


def _match() -> MatchRecord:
    return MatchRecord(
        fixture_id=123,
        kickoff=datetime(2026, 11, 20, 20, 0, tzinfo=UTC),
        season=2026,
        competition_id=39,
        home_team_id=42,
        away_team_id=49,
        home_goals=2,
        away_goals=1,
    )


def test_round_trips_domain_match() -> None:
    row = HistoricalFixtureRow.from_domain(_match())

    assert row.to_domain() == _match()


def test_database_values_match_column_names() -> None:
    values = HistoricalFixtureRow.values_from_domain(_match())

    assert values == {
        "fixture_id": 123,
        "kickoff": datetime(2026, 11, 20, 20, 0, tzinfo=UTC),
        "season": 2026,
        "competition_id": 39,
        "home_team_id": 42,
        "away_team_id": 49,
        "home_goals": 2,
        "away_goals": 1,
    }
