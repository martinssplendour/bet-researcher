import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.services.historical_match_loader import (
    HistoricalMatchRequest,
    load_historical_matches,
)

pytestmark = pytest.mark.unit


def _match(fixture_id: int, competition_id: int = 39) -> MatchRecord:
    return MatchRecord(
        fixture_id=fixture_id,
        kickoff=datetime(2026, 11, fixture_id % 20 + 1, tzinfo=UTC),
        season=2026,
        competition_id=competition_id,
        home_team_id=42,
        away_team_id=49,
        home_goals=2,
        away_goals=1,
    )


@dataclass
class FakeFixtureSource:
    calls: list[tuple[int | None, int | None, int]] = field(default_factory=list)

    async def completed_matches(
        self,
        *,
        season: int,
        team_id: int | None = None,
        league_id: int | None = None,
    ) -> tuple[MatchRecord, ...]:
        self.calls.append((team_id, league_id, season))
        if league_id is not None:
            return (_match(100 + season % 10),)
        if team_id == 42:
            return (_match(201), _match(301, competition_id=2))
        return (_match(201), _match(401, competition_id=3))


def test_loads_current_team_form_and_two_league_seasons_without_redundant_calls() -> None:
    source = FakeFixtureSource()
    request = HistoricalMatchRequest(
        home_team_id=42,
        away_team_id=49,
        league_id=39,
        current_season=2026,
        previous_season=2025,
    )

    matches = asyncio.run(load_historical_matches(source, request))

    assert source.calls == [
        (42, None, 2026),
        (49, None, 2026),
        (None, 39, 2026),
        (None, 39, 2025),
    ]
    assert [match.fixture_id for match in matches] == [201, 301, 401, 105, 106]


@pytest.mark.parametrize(
    ("home_team_id", "away_team_id", "league_id", "current_season", "previous_season"),
    [
        (0, 49, 39, 2026, 2025),
        (42, 0, 39, 2026, 2025),
        (42, 49, 0, 2026, 2025),
        (42, 42, 39, 2026, 2025),
        (42, 49, 39, 2025, 2026),
    ],
)
def test_rejects_invalid_requests(
    home_team_id: int,
    away_team_id: int,
    league_id: int,
    current_season: int,
    previous_season: int,
) -> None:
    with pytest.raises(ValueError, match=r"positive|different|precede"):
        HistoricalMatchRequest(
            home_team_id=home_team_id,
            away_team_id=away_team_id,
            league_id=league_id,
            current_season=current_season,
            previous_season=previous_season,
        )
