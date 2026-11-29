import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pytest

from bet_researcher.domain.history_window import WeightedMatch, WindowTier
from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.domain.selections import Market, MatchPeriod, Selection
from bet_researcher.integrations.api_football_analysis_models import (
    ApiStandings,
    ApiTeamStatistics,
)
from bet_researcher.integrations.api_football_models import (
    ApiFixture,
    ApiFixturePlayers,
    ApiInjury,
    ApiPlayerStatistics,
)
from bet_researcher.services.api_football_fact_sheet_source import (
    ApiFootballFactSheetSource,
    LoadedStatisticalFactSheet,
    _main_player_competition,
)
from bet_researcher.services.fixture_resolver import team_names_match
from bet_researcher.services.research_models import MatchResearchInput, ResearchSelection

pytestmark = pytest.mark.unit
KICKOFF = datetime(2026, 12, 1, 20, tzinfo=UTC)


def _fixture() -> ApiFixture:
    return ApiFixture.model_validate(
        {
            "fixture": {"id": 900, "date": KICKOFF.isoformat(), "status": {"short": "NS"}},
            "league": {"id": 39, "name": "Premier League", "season": 2026},
            "teams": {
                "home": {"id": 42, "name": "Arsenal FC"},
                "away": {"id": 49, "name": "Chelsea"},
            },
            "goals": {"home": None, "away": None},
        }
    )


def _injury(fixture_id: int, team_id: int, player: str) -> ApiInjury:
    return ApiInjury.model_validate(
        {
            "player": {"id": fixture_id + team_id, "name": player, "type": "Missing Fixture"},
            "team": {"id": team_id, "name": "Arsenal FC" if team_id == 42 else "Chelsea"},
            "fixture": {"id": fixture_id},
            "league": {"id": 39, "name": "Premier League", "season": 2026},
        }
    )


def _record(fixture_id: int, season: int, home: int, away: int) -> MatchRecord:
    return MatchRecord(
        fixture_id=fixture_id,
        kickoff=datetime(season, 10, fixture_id % 20 + 1, tzinfo=UTC),
        season=season,
        competition_id=39,
        home_team_id=home,
        away_team_id=away,
        home_goals=2,
        away_goals=1,
    )


def _statistics(team_id: int, name: str) -> ApiTeamStatistics:
    return ApiTeamStatistics.model_validate(
        {
            "league": {"id": 39, "season": 2026},
            "team": {"id": team_id, "name": name},
            "fixtures": {
                "played": {"total": 8},
                "wins": {"total": 4},
                "draws": {"total": 2},
                "loses": {"total": 2},
            },
            "goals": {
                "for": {"total": {"total": 12}, "average": {"total": "1.5"}},
                "against": {"total": {"total": 8}, "average": {"total": "1.0"}},
            },
        }
    )


@dataclass
class FakeProvider:
    fixture_batches: list[tuple[int, ...]] = field(default_factory=list)
    fixture_dates: list[date] = field(default_factory=list)
    injury_batches: list[tuple[int, ...]] = field(default_factory=list)
    player_seasons: list[tuple[int, int, int]] = field(default_factory=list)
    player_fixtures: list[int] = field(default_factory=list)
    event_batches: list[tuple[int, ...]] = field(default_factory=list)

    async def fixtures_by_ids(self, fixture_ids: tuple[int, ...]) -> tuple[ApiFixture, ...]:
        self.fixture_batches.append(fixture_ids)
        return (_fixture(),)

    async def fixtures_on_date(self, match_date: date) -> tuple[ApiFixture, ...]:
        self.fixture_dates.append(match_date)
        return (_fixture(),)

    async def injuries_for_fixtures(self, fixture_ids: tuple[int, ...]) -> tuple[ApiInjury, ...]:
        self.injury_batches.append(fixture_ids)
        return (_injury(900, 42, "Gabriel"), _injury(901, 42, "Unrelated Player"))

    async def completed_matches(
        self,
        *,
        season: int,
        team_id: int | None = None,
        league_id: int | None = None,
    ) -> tuple[MatchRecord, ...]:
        if league_id is not None:
            return (
                _record(1 if season == 2026 else 2, season, 42, 50),
                _record(3 if season == 2026 else 4, season, 51, 49),
            )
        if team_id == 42:
            return (_record(5, season, 42, 52),)
        return (_record(6, season, 53, 49),)

    async def standings(
        self, *, league_id: int, season: int, team_id: int | None = None
    ) -> tuple[ApiStandings, ...]:
        del team_id
        entries = [
            {
                "rank": rank,
                "team": {"id": identifier, "name": name},
                "points": 20 - rank,
                "goalsDiff": 5 - rank,
                "group": "Premier League",
            }
            for rank, identifier, name in ((1, 42, "Arsenal FC"), (2, 49, "Chelsea"))
        ]
        return (
            ApiStandings.model_validate(
                {"league": {"id": league_id, "season": season, "standings": [entries]}}
            ),
        )

    async def team_statistics(
        self,
        *,
        team_id: int,
        league_id: int,
        season: int,
        through_date: date | None = None,
    ) -> ApiTeamStatistics:
        del league_id, season, through_date
        return _statistics(team_id, "Arsenal FC" if team_id == 42 else "Chelsea")

    async def season_players(
        self, *, team_id: int, league_id: int, season: int
    ) -> tuple[ApiPlayerStatistics, ...]:
        self.player_seasons.append((team_id, league_id, season))
        return ()

    async def fixture_players(self, fixture_id: int) -> tuple[ApiFixturePlayers, ...]:
        self.player_fixtures.append(fixture_id)
        return ()

    async def completed_fixtures_with_events(
        self, fixture_ids: tuple[int, ...]
    ) -> tuple[ApiFixture, ...]:
        self.event_batches.append(fixture_ids)
        return ()


@dataclass
class FakeHistoryStore:
    saved: tuple[MatchRecord, ...] = ()

    async def upsert_many(self, matches: Sequence[MatchRecord]) -> int:
        self.saved = tuple(matches)
        return len(self.saved)


def _match() -> MatchResearchInput:
    return MatchResearchInput(
        client_match_id="m1",
        fixture_id=900,
        home_team="Arsenal",
        away_team="Chelsea FC",
        kickoff=KICKOFF,
        selections=(ResearchSelection(Selection(Market.BOTH_SCORE_YES)),),
    )


def test_batches_fixture_and_injury_calls_then_builds_the_phase_one_sheet() -> None:
    provider = FakeProvider()
    store = FakeHistoryStore()
    source = ApiFootballFactSheetSource(provider, store)
    match = _match()

    async def run() -> LoadedStatisticalFactSheet:
        await source.prepare((match,))
        return await source.load(match)

    loaded = asyncio.run(run())

    assert provider.fixture_batches == [(900,)]
    assert provider.fixture_dates == []
    assert provider.injury_batches == [(900,)]
    assert loaded.fixture.fixture.id == 900
    assert loaded.competition_name == "Premier League"
    assert [injury.player.name for injury in loaded.sheet.home.injuries] == ["Gabriel"]
    assert loaded.sheet.away.injuries == ()
    assert loaded.sheet.baseline_expected_goals.home > 0
    assert provider.player_seasons == [(42, 39, 2026), (49, 39, 2026)]
    assert set(provider.player_fixtures) == {1, 2, 3, 4, 5, 6}
    assert provider.event_batches == []
    assert loaded.goal_timing is None
    assert loaded.player_evidence_available is False
    assert store.saved


def test_half_period_prediction_loads_goal_events_in_one_batch() -> None:
    provider = FakeProvider()
    source = ApiFootballFactSheetSource(provider, FakeHistoryStore())
    match = MatchResearchInput(
        client_match_id="half-market",
        fixture_id=900,
        home_team="Arsenal",
        away_team="Chelsea FC",
        kickoff=KICKOFF,
        selections=(
            ResearchSelection(
                Selection(
                    Market.TOTAL_OVER,
                    line=0.5,
                    period=MatchPeriod.FIRST_HALF,
                )
            ),
        ),
    )

    async def run() -> None:
        await source.prepare((match,))
        await source.load(match)

    asyncio.run(run())

    assert len(provider.event_batches) == 1
    assert set(provider.event_batches[0]) == {1, 2, 3, 4, 5, 6}


@pytest.mark.parametrize(
    ("ticket_name", "provider_name"),
    [
        ("Paderborn", "SC Paderborn 07"),
        ("Schalke", "FC Schalke 04"),
        ("Bayern Munich", "Bayern M\u00fcnchen"),
        ("Cologne", "1. FC K\u00f6ln"),
        ("SV 07 Elversberg", "SV Elversberg"),
    ],
)
def test_matches_common_ticket_names_to_provider_names(
    ticket_name: str, provider_name: str
) -> None:
    assert team_names_match(ticket_name, provider_name)


def test_player_stats_use_the_main_current_season_competition() -> None:
    history = tuple(
        WeightedMatch(
            match=MatchRecord(
                fixture_id=fixture_id,
                kickoff=datetime(2026, 10, fixture_id, tzinfo=UTC),
                season=2026,
                competition_id=competition_id,
                home_team_id=42,
                away_team_id=100 + fixture_id,
                home_goals=1,
                away_goals=0,
            ),
            tier=WindowTier.CURRENT_SEASON_OTHER_COMPETITION,
            weight=0.7,
        )
        for fixture_id, competition_id in ((1, 39), (2, 39), (3, 39), (4, 2))
    )

    assert _main_player_competition(history, season=2026, fallback=2) == 39
