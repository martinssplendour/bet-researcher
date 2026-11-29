"""Production Phase 1 orchestration for one goals analysis.

Fixture identity is resolved once, expensive fixture/injury lookups are batchable, and all
historical provider responses flow through the shared PostgreSQL cache before the deterministic
fact-sheet builder runs. User research itself is never written to PostgreSQL.
"""

import asyncio
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from bet_researcher.core.errors import IntegrationError
from bet_researcher.domain.goal_timing import (
    GoalEventHistory,
    GoalTimingProfile,
    HistoricalGoalEvent,
    build_goal_timing_profile,
)
from bet_researcher.domain.history_window import WeightedMatch
from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.domain.selections import MatchPeriod
from bet_researcher.integrations.api_football_analysis_models import (
    ApiStandings,
    ApiTeamStatistics,
)
from bet_researcher.integrations.api_football_models import (
    ApiFixture,
    ApiFixturePlayers,
    ApiInjury,
    ApiPlayerStatistics,
    ApiTeam,
)
from bet_researcher.services.fixture_resolver import (
    FixtureResolutionRequest,
    FixtureResolver,
    TeamAliasCache,
    TeamPairResolver,
    normalise_team_name,
)
from bet_researcher.services.historical_match_loader import (
    HistoricalMatchRequest,
    load_historical_matches,
)
from bet_researcher.services.player_evidence import (
    TeamPlayerEvidence,
    build_team_player_evidence,
    recent_fixture_ids,
)
from bet_researcher.services.research_models import MatchResearchInput
from bet_researcher.services.statistical_fact_sheet import (
    StatisticalFactSheet,
    build_statistical_fact_sheet,
)

MAX_FIXTURE_BATCH = 20


class FootballFactProvider(Protocol):
    async def fixtures_on_date(self, match_date: date) -> tuple[ApiFixture, ...]: ...

    async def fixtures_by_ids(self, fixture_ids: tuple[int, ...]) -> tuple[ApiFixture, ...]: ...

    async def completed_fixtures_with_events(
        self, fixture_ids: tuple[int, ...]
    ) -> tuple[ApiFixture, ...]: ...

    async def search_teams(self, query: str) -> tuple[ApiTeam, ...]: ...

    async def upcoming_fixtures(
        self, team_id: int, *, count: int = 50
    ) -> tuple[ApiFixture, ...]: ...

    async def injuries_for_fixtures(
        self, fixture_ids: tuple[int, ...]
    ) -> tuple[ApiInjury, ...]: ...

    async def completed_matches(
        self,
        *,
        season: int,
        team_id: int | None = None,
        league_id: int | None = None,
    ) -> tuple[MatchRecord, ...]: ...

    async def standings(
        self, *, league_id: int, season: int, team_id: int | None = None
    ) -> tuple[ApiStandings, ...]: ...

    async def team_statistics(
        self,
        *,
        team_id: int,
        league_id: int,
        season: int,
        through_date: date | None = None,
    ) -> ApiTeamStatistics: ...

    async def season_players(
        self, *, team_id: int, league_id: int, season: int
    ) -> tuple[ApiPlayerStatistics, ...]: ...

    async def fixture_players(self, fixture_id: int) -> tuple[ApiFixturePlayers, ...]: ...


class HistoricalFixtureStore(Protocol):
    async def upsert_many(self, matches: Sequence[MatchRecord]) -> int: ...


@dataclass(frozen=True, slots=True)
class LoadedStatisticalFactSheet:
    fixture: ApiFixture
    competition_name: str
    sheet: StatisticalFactSheet
    home_player_evidence: TeamPlayerEvidence | None = None
    away_player_evidence: TeamPlayerEvidence | None = None
    player_evidence_available: bool | None = None
    goal_timing: GoalTimingProfile | None = None


class ApiFootballFactSheetSource:
    """Load provider facts and build the deterministic Phase 1 handoff."""

    def __init__(
        self,
        provider: FootballFactProvider,
        history_store: HistoricalFixtureStore,
        *,
        team_resolver: TeamPairResolver | None = None,
        alias_cache: TeamAliasCache | None = None,
    ) -> None:
        self._provider = provider
        self._fixture_resolver = FixtureResolver(
            provider,
            team_resolver=team_resolver,
            alias_cache=alias_cache,
        )
        self._history_store = history_store
        self._fixtures: dict[tuple[object, ...], ApiFixture] = {}
        self._injuries: dict[int, tuple[ApiInjury, ...]] = {}
        self._prepared_lock = asyncio.Lock()

    async def prepare(self, matches: tuple[MatchResearchInput, ...]) -> None:
        """Batch fixture and injury requests before per-match analysis tasks fan out."""
        if not matches:
            return
        fixtures = await self._resolve_many(matches)
        fixture_ids = tuple(dict.fromkeys(fixture.fixture.id for fixture in fixtures))
        injuries: list[ApiInjury] = []
        for start in range(0, len(fixture_ids), MAX_FIXTURE_BATCH):
            batch = fixture_ids[start : start + MAX_FIXTURE_BATCH]
            injuries.extend(await self._provider.injuries_for_fixtures(batch))
        by_fixture: dict[int, list[ApiInjury]] = defaultdict(list)
        for injury in injuries:
            by_fixture[injury.fixture.id].append(injury)
        async with self._prepared_lock:
            self._fixtures.update(
                {
                    _match_key(match): fixture
                    for match, fixture in zip(matches, fixtures, strict=True)
                }
            )
            for fixture_id in fixture_ids:
                self._injuries[fixture_id] = tuple(by_fixture[fixture_id])

    async def load(self, match: MatchResearchInput) -> LoadedStatisticalFactSheet:
        key = _match_key(match)
        async with self._prepared_lock:
            fixture = self._fixtures.get(key)
        if fixture is None:
            fixture = (await self._resolve_many((match,)))[0]
        self._validate_fixture(match, fixture)

        fixture_id = fixture.fixture.id
        league_id = fixture.league.id
        season = fixture.league.season
        home_id = fixture.teams.home.id
        away_id = fixture.teams.away.id
        history_request = HistoricalMatchRequest(
            home_team_id=home_id,
            away_team_id=away_id,
            league_id=league_id,
            current_season=season,
            previous_season=season - 1,
        )

        async with self._prepared_lock:
            prepared_injuries = self._injuries.get(fixture_id)
        history_task = asyncio.create_task(load_historical_matches(self._provider, history_request))
        standings_task = asyncio.create_task(
            self._provider.standings(league_id=league_id, season=season)
        )
        home_statistics_task = asyncio.create_task(
            self._provider.team_statistics(
                team_id=home_id,
                league_id=league_id,
                season=season,
                through_date=fixture.fixture.date.date(),
            )
        )
        away_statistics_task = asyncio.create_task(
            self._provider.team_statistics(
                team_id=away_id,
                league_id=league_id,
                season=season,
                through_date=fixture.fixture.date.date(),
            )
        )
        injuries_task = (
            None
            if prepared_injuries is not None
            else asyncio.create_task(self._provider.injuries_for_fixtures((fixture_id,)))
        )
        historical, standings, home_statistics, away_statistics = await asyncio.gather(
            history_task,
            standings_task,
            home_statistics_task,
            away_statistics_task,
        )
        injuries = prepared_injuries
        if injuries is None:
            if injuries_task is None:  # defensive: the branches above must create one
                raise RuntimeError("The fixture injury request was not prepared.")
            injuries = await injuries_task
        await self._history_store.upsert_many(historical)

        head_to_head = tuple(
            sorted(
                (
                    record
                    for record in historical
                    if {record.home_team_id, record.away_team_id} == {home_id, away_id}
                ),
                key=lambda record: (record.kickoff, record.fixture_id),
            )[-10:]
        )
        sheet = build_statistical_fact_sheet(
            fixture=fixture,
            historical_matches=historical,
            standings=standings,
            home_statistics=home_statistics,
            away_statistics=away_statistics,
            injuries=injuries,
            head_to_head=head_to_head,
            # The model is intentionally independent of bookmaker prices. This also saves
            # a paginated provider call and keeps every downstream market derived from xG.
            odds=(),
        )
        player_task = asyncio.create_task(self._load_player_evidence(sheet))
        goal_timing: GoalTimingProfile | None = None
        if _needs_goal_timing(match):
            timing_task = asyncio.create_task(self._load_goal_timing(sheet))
            (
                (home_players, away_players, player_evidence_available),
                goal_timing,
            ) = await asyncio.gather(player_task, timing_task)
        else:
            home_players, away_players, player_evidence_available = await player_task
        return LoadedStatisticalFactSheet(
            fixture=fixture,
            competition_name=fixture.league.name or f"competition {league_id}",
            sheet=sheet,
            home_player_evidence=home_players,
            away_player_evidence=away_players,
            player_evidence_available=player_evidence_available,
            goal_timing=goal_timing,
        )

    async def _load_goal_timing(self, sheet: StatisticalFactSheet) -> GoalTimingProfile | None:
        """Load recent completed timelines in batches and derive reusable half splits."""
        fixture_ids = tuple(
            dict.fromkeys(
                item.match.fixture_id for item in (*sheet.home.history, *sheet.away.history)
            )
        )
        if not fixture_ids:
            return None
        fixtures: list[ApiFixture] = []
        try:
            for start in range(0, len(fixture_ids), MAX_FIXTURE_BATCH):
                fixtures.extend(
                    await self._provider.completed_fixtures_with_events(
                        fixture_ids[start : start + MAX_FIXTURE_BATCH]
                    )
                )
        except IntegrationError:
            return None
        if not fixtures:
            return None
        fetched_ids = frozenset(fixture.fixture.id for fixture in fixtures)
        goals = tuple(
            HistoricalGoalEvent(
                fixture_id=fixture.fixture.id,
                team_id=event.team.id,
                elapsed=event.time.elapsed,
                extra=event.time.extra,
            )
            for fixture in fixtures
            for event in fixture.events
            if event.type.casefold() == "goal" and event.detail.casefold() != "missed penalty"
        )
        return build_goal_timing_profile(
            home_team_id=sheet.home.team_id,
            away_team_id=sheet.away.team_id,
            home_history=sheet.home.history,
            away_history=sheet.away.history,
            events=GoalEventHistory(fixture_ids=fetched_ids, goals=goals),
        )

    async def _load_player_evidence(
        self, sheet: StatisticalFactSheet
    ) -> tuple[TeamPlayerEvidence | None, TeamPlayerEvidence | None, bool]:
        """Load a bounded, cached player sample without making base research fragile."""
        home_player_competition = _main_player_competition(
            sheet.home.history,
            season=sheet.season,
            fallback=sheet.competition_id,
        )
        away_player_competition = _main_player_competition(
            sheet.away.history,
            season=sheet.season,
            fallback=sheet.competition_id,
        )
        home_season_task = asyncio.create_task(
            self._safe_season_players(
                team_id=sheet.home.team_id,
                league_id=home_player_competition,
                season=sheet.season,
            )
        )
        away_season_task = asyncio.create_task(
            self._safe_season_players(
                team_id=sheet.away.team_id,
                league_id=away_player_competition,
                season=sheet.season,
            )
        )
        fixture_ids = recent_fixture_ids(sheet.home.history, sheet.away.history)
        performance_tasks = {
            fixture_id: asyncio.create_task(self._safe_fixture_players(fixture_id))
            for fixture_id in fixture_ids
        }
        home_season, away_season = await asyncio.gather(home_season_task, away_season_task)
        performances = {
            fixture_id: result
            for fixture_id, task in performance_tasks.items()
            if (result := await task) is not None
        }
        home = (
            build_team_player_evidence(
                team_id=sheet.home.team_id,
                team_name=sheet.home.team_name,
                team_goals=(
                    sheet.home.season_statistics.goals.for_.total.total
                    if home_player_competition == sheet.competition_id
                    else None
                ),
                history=sheet.home.history,
                season_players=home_season,
                fixture_players=performances,
                injuries=sheet.home.injuries,
            )
            if home_season
            else None
        )
        away = (
            build_team_player_evidence(
                team_id=sheet.away.team_id,
                team_name=sheet.away.team_name,
                team_goals=(
                    sheet.away.season_statistics.goals.for_.total.total
                    if away_player_competition == sheet.competition_id
                    else None
                ),
                history=sheet.away.history,
                season_players=away_season,
                fixture_players=performances,
                injuries=sheet.away.injuries,
            )
            if away_season
            else None
        )
        complete = (
            home is not None
            and away is not None
            and bool(home.players)
            and bool(away.players)
            and home.recent_matches_checked > 0
            and away.recent_matches_checked > 0
        )
        return home, away, complete

    async def _safe_season_players(
        self, *, team_id: int, league_id: int, season: int
    ) -> tuple[ApiPlayerStatistics, ...] | None:
        try:
            return await self._provider.season_players(
                team_id=team_id,
                league_id=league_id,
                season=season,
            )
        except IntegrationError:
            return None

    async def _safe_fixture_players(self, fixture_id: int) -> tuple[ApiFixturePlayers, ...] | None:
        try:
            return await self._provider.fixture_players(fixture_id)
        except IntegrationError:
            return None

    async def _resolve_many(
        self, matches: tuple[MatchResearchInput, ...]
    ) -> tuple[ApiFixture, ...]:
        return await self._fixture_resolver.resolve_many(
            tuple(
                FixtureResolutionRequest(
                    fixture_id=match.fixture_id,
                    home_team=match.home_team,
                    away_team=match.away_team,
                    kickoff=match.kickoff,
                )
                for match in matches
            )
        )

    @staticmethod
    def _validate_fixture(match: MatchResearchInput, fixture: ApiFixture) -> None:
        if match.fixture_id is not None and fixture.fixture.id != match.fixture_id:
            raise IntegrationError(
                "The resolved API-Football fixture ID does not match the request."
            )


def _match_key(match: MatchResearchInput) -> tuple[object, ...]:
    return (
        match.fixture_id,
        normalise_team_name(match.home_team),
        normalise_team_name(match.away_team),
        match.kickoff.isoformat() if match.kickoff is not None else None,
    )


def _needs_goal_timing(match: MatchResearchInput) -> bool:
    """Avoid event calls unless a period market may need a separate goal table."""
    return any(
        item.selection is None or item.selection.period is not MatchPeriod.FULL_TIME
        for item in match.selections
    )


def _main_player_competition(
    history: tuple[WeightedMatch, ...], *, season: int, fallback: int
) -> int:
    current = tuple(item.match.competition_id for item in history if item.match.season == season)
    if not current:
        return fallback
    counts = Counter(current)
    return max(counts, key=lambda competition: (counts[competition], competition == fallback))
