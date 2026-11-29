"""Resolve user-entered fixture names against API-Football's canonical fixtures."""

import logging
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Literal, Protocol

from bet_researcher.core.errors import IntegrationError
from bet_researcher.integrations.api_football_models import ApiFixture, ApiTeam
from bet_researcher.services.team_alias_cache import TeamAlias

MAX_KICKOFF_DIFFERENCE = timedelta(hours=12)
MIN_TEAM_NAME_SIMILARITY = 0.78
AMBIGUITY_MARGIN = 0.03
MAX_UPCOMING_FIXTURES = 50
MAX_TEAM_CANDIDATES = 10
MAX_DATED_FIXTURE_CANDIDATES = 16
MIN_SEARCH_CANDIDATE_SIMILARITY = 0.60
_CLUB_TOKENS = frozenset({"afc", "cf", "club", "fc", "sc"})
_TEAM_TOKEN_ALIASES = {
    "cologne": "koln",
    "munich": "munchen",
    "utd": "united",
}
_TEAM_PHRASE_ALIASES = {
    "man u": "manchester united",
    "man united": "manchester united",
    "man utd": "manchester united",
}
_SECONDARY_TEAM_PATTERN = re.compile(
    r"(?:\bu(?:18|19|20|21|23)\b|\bwomen\b|\breserves?\b|\byouth\b|\bii\b|\bb\b|\bw\b)",
    re.IGNORECASE,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FixtureResolutionRequest:
    """The identity hints available from one editable ticket row."""

    home_team: str
    away_team: str
    kickoff: datetime | None = None
    fixture_id: int | None = None

    def __post_init__(self) -> None:
        if not self.home_team.strip() or not self.away_team.strip():
            raise ValueError("Fixture team names cannot be blank.")
        if self.kickoff is not None and (
            self.kickoff.tzinfo is None or self.kickoff.utcoffset() is None
        ):
            raise ValueError("Fixture kickoff must include a timezone.")
        if self.fixture_id is not None and self.fixture_id <= 0:
            raise ValueError("Fixture id must be positive when supplied.")

    @property
    def match_date(self) -> date | None:
        return self.kickoff.date() if self.kickoff is not None else None


class FixtureSource(Protocol):
    async def fixtures_on_date(self, match_date: date) -> tuple[ApiFixture, ...]: ...

    async def fixtures_by_ids(self, fixture_ids: tuple[int, ...]) -> tuple[ApiFixture, ...]: ...

    async def search_teams(self, query: str) -> tuple[ApiTeam, ...]: ...

    async def upcoming_fixtures(
        self, team_id: int, *, count: int = MAX_UPCOMING_FIXTURES
    ) -> tuple[ApiFixture, ...]: ...


@dataclass(frozen=True, slots=True)
class TeamPairCandidates:
    """Provider-owned IDs Gemini may choose for one user-entered match."""

    request_id: int
    home_team: str
    away_team: str
    home_candidates: tuple[ApiTeam, ...]
    away_candidates: tuple[ApiTeam, ...]
    valid_pairs: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class TeamPairSelection:
    home_team_id: int
    away_team_id: int
    confidence: Literal["medium", "high"]


class TeamPairResolver(Protocol):
    async def resolve_many(
        self, requests: tuple[TeamPairCandidates, ...]
    ) -> dict[int, TeamPairSelection]: ...


class TeamAliasCache(Protocol):
    async def get(self, alias_key: str) -> TeamAlias | None: ...

    async def put(self, alias_key: str, alias: TeamAlias) -> None: ...


class FixtureResolver:
    """Batch provider lookups, then resolve each row using guarded fuzzy matching."""

    def __init__(
        self,
        source: FixtureSource,
        *,
        clock: Callable[[], datetime] | None = None,
        team_resolver: TeamPairResolver | None = None,
        alias_cache: TeamAliasCache | None = None,
    ) -> None:
        self._source = source
        self._clock = clock or (lambda: datetime.now(UTC))
        self._team_resolver = team_resolver
        self._alias_cache = alias_cache

    async def resolve_many(
        self, requests: tuple[FixtureResolutionRequest, ...]
    ) -> tuple[ApiFixture, ...]:
        """Resolve explicit IDs, dated hints and undated upcoming fixtures efficiently."""
        if not requests:
            return ()

        now = self._now()
        resolved: dict[FixtureResolutionRequest, ApiFixture] = {}

        identified = tuple(request for request in requests if request.fixture_id is not None)
        if identified:
            fixture_ids = tuple(
                dict.fromkeys(
                    request.fixture_id for request in identified if request.fixture_id is not None
                )
            )
            fixtures = await self._source.fixtures_by_ids(fixture_ids)
            by_id: dict[int, list[ApiFixture]] = defaultdict(list)
            for fixture in fixtures:
                by_id[fixture.fixture.id].append(fixture)
            for request in identified:
                matches = by_id[request.fixture_id]  # type: ignore[index]
                if len(matches) != 1:
                    detail = "more than once" if matches else ""
                    raise IntegrationError(
                        f"Could not resolve API-Football fixture {request.fixture_id}"
                        f"{f' {detail}' if detail else ''}."
                    )
                resolved[request] = matches[0]

        by_date: dict[date, list[FixtureResolutionRequest]] = defaultdict(list)
        for request in requests:
            if request.fixture_id is None and request.match_date is not None:
                by_date[request.match_date].append(request)

        fixture_options: dict[FixtureResolutionRequest, tuple[ApiFixture, ...]] = {}
        pending: list[tuple[FixtureResolutionRequest, TeamPairCandidates]] = []
        next_request_id = 0
        for match_date in sorted(by_date):
            fixtures = await self._source.fixtures_on_date(match_date)
            for request in by_date[match_date]:
                try:
                    resolved[request] = resolve_fixture(request, fixtures, now=now)
                except IntegrationError:
                    options = _rank_dated_fixture_candidates(request, fixtures)
                    fixture_options[request] = options
                    candidates = _candidates_from_fixtures(next_request_id, request, options)
                    pending.append((request, candidates))
                    next_request_id += 1

        undated = tuple(
            request
            for request in requests
            if request.fixture_id is None and request.kickoff is None
        )
        team_search_cache: dict[str, tuple[ApiTeam, ...]] = {}
        fixture_cache: dict[int, tuple[ApiFixture, ...]] = {}
        for request in undated:
            home_candidates = await self._team_candidates(
                request.home_team, team_search_cache=team_search_cache
            )
            obvious = await self._resolve_obvious_upcoming(
                request,
                now=now,
                home_candidates=home_candidates,
                fixture_cache=fixture_cache,
            )
            if obvious is not None:
                resolved[request] = obvious
                continue
            away_candidates = await self._team_candidates(
                request.away_team, team_search_cache=team_search_cache
            )
            pending.append(
                (
                    request,
                    TeamPairCandidates(
                        request_id=next_request_id,
                        home_team=request.home_team,
                        away_team=request.away_team,
                        home_candidates=home_candidates,
                        away_candidates=away_candidates,
                    ),
                )
            )
            next_request_id += 1

        unresolved: list[tuple[FixtureResolutionRequest, TeamPairCandidates]] = []
        for request, candidates in pending:
            cached = await self._cached_selection(candidates)
            verified_fixture = await self._verify_selection(
                request,
                candidates,
                cached,
                now=now,
                dated_fixtures=fixture_options.get(request, ()),
                fixture_cache=fixture_cache,
            )
            if verified_fixture is None:
                unresolved.append((request, candidates))
            else:
                resolved[request] = verified_fixture

        ai_selections = (
            await self._team_resolver.resolve_many(
                tuple(candidates for _, candidates in unresolved)
            )
            if unresolved and self._team_resolver is not None
            else {}
        )
        for request, candidates in unresolved:
            selection = ai_selections.get(candidates.request_id)
            verified_fixture = await self._verify_selection(
                request,
                candidates,
                selection,
                now=now,
                dated_fixtures=fixture_options.get(request, ()),
                fixture_cache=fixture_cache,
            )
            if verified_fixture is None:
                verified_fixture, selection = await self._resolve_from_candidate_pairs(
                    request,
                    candidates,
                    now=now,
                    dated_fixtures=fixture_options.get(request, ()),
                    fixture_cache=fixture_cache,
                )
            if verified_fixture is None or selection is None:
                raise IntegrationError(
                    f"Could not safely identify the scheduled {request.home_team} v "
                    f"{request.away_team} fixture. Check both team names or choose the "
                    "optional match date."
                )
            resolved[request] = verified_fixture
            await self._cache_verified_aliases(candidates, selection)
        return tuple(resolved[request] for request in requests)

    async def _team_candidates(
        self,
        name: str,
        *,
        team_search_cache: dict[str, tuple[ApiTeam, ...]],
    ) -> tuple[ApiTeam, ...]:
        teams: list[ApiTeam] = []
        for query in team_search_queries(name):
            cache_key = query.casefold()
            if cache_key not in team_search_cache:
                team_search_cache[cache_key] = await self._source.search_teams(query)
            teams.extend(team_search_cache[cache_key])
            ranked = rank_team_candidates(name, tuple(teams))
            requested_secondary = _is_secondary_team(name)
            acceptable = tuple(
                team for team in ranked if requested_secondary or not _is_secondary_team(team.name)
            )
            if (
                acceptable
                and max(team_name_similarity(name, team.name) for team in acceptable)
                >= MIN_SEARCH_CANDIDATE_SIMILARITY
            ):
                break
        return rank_team_candidates(name, tuple(teams))

    async def _resolve_obvious_upcoming(
        self,
        request: FixtureResolutionRequest,
        *,
        now: datetime,
        home_candidates: tuple[ApiTeam, ...],
        fixture_cache: dict[int, tuple[ApiFixture, ...]],
    ) -> ApiFixture | None:
        for team in home_candidates:
            if team_name_similarity(request.home_team, team.name) < MIN_TEAM_NAME_SIMILARITY:
                continue
            if _is_secondary_team(team.name) and not _is_secondary_team(request.home_team):
                continue
            if team.id not in fixture_cache:
                fixture_cache[team.id] = await self._source.upcoming_fixtures(
                    team.id, count=MAX_UPCOMING_FIXTURES
                )
            try:
                return resolve_fixture(request, fixture_cache[team.id], now=now)
            except IntegrationError:
                continue
        return None

    async def _cached_selection(self, candidates: TeamPairCandidates) -> TeamPairSelection | None:
        if self._alias_cache is None:
            return None
        home = await self._alias_cache.get(alias_cache_key(candidates.home_team))
        away = await self._alias_cache.get(alias_cache_key(candidates.away_team))
        if home is None or away is None:
            return None
        if home.team_id not in {team.id for team in candidates.home_candidates}:
            return None
        if away.team_id not in {team.id for team in candidates.away_candidates}:
            return None
        if candidates.valid_pairs and (home.team_id, away.team_id) not in candidates.valid_pairs:
            return None
        return TeamPairSelection(home.team_id, away.team_id, "high")

    async def _verify_selection(
        self,
        request: FixtureResolutionRequest,
        candidates: TeamPairCandidates,
        selection: TeamPairSelection | None,
        *,
        now: datetime,
        dated_fixtures: tuple[ApiFixture, ...],
        fixture_cache: dict[int, tuple[ApiFixture, ...]],
    ) -> ApiFixture | None:
        if selection is None:
            return None
        if selection.home_team_id not in {team.id for team in candidates.home_candidates}:
            return None
        if selection.away_team_id not in {team.id for team in candidates.away_candidates}:
            return None
        fixtures = dated_fixtures
        if request.kickoff is None:
            if selection.home_team_id not in fixture_cache:
                fixture_cache[selection.home_team_id] = await self._source.upcoming_fixtures(
                    selection.home_team_id, count=MAX_UPCOMING_FIXTURES
                )
            fixtures = fixture_cache[selection.home_team_id]
        return _verified_pair_fixture(request, selection, fixtures, now=now)

    async def _resolve_from_candidate_pairs(
        self,
        request: FixtureResolutionRequest,
        candidates: TeamPairCandidates,
        *,
        now: datetime,
        dated_fixtures: tuple[ApiFixture, ...],
        fixture_cache: dict[int, tuple[ApiFixture, ...]],
    ) -> tuple[ApiFixture | None, TeamPairSelection | None]:
        away_ids = {team.id for team in candidates.away_candidates}
        fixtures = dated_fixtures
        for home in candidates.home_candidates:
            if request.kickoff is None:
                if home.id not in fixture_cache:
                    fixture_cache[home.id] = await self._source.upcoming_fixtures(
                        home.id, count=MAX_UPCOMING_FIXTURES
                    )
                fixtures = fixture_cache[home.id]
            matches = tuple(
                fixture
                for fixture in fixtures
                if fixture.teams.home.id == home.id
                and fixture.teams.away.id in away_ids
                and (request.kickoff is not None or fixture.fixture.date >= now)
            )
            if matches:
                best = min(matches, key=lambda item: (item.fixture.date, item.fixture.id))
                selection = TeamPairSelection(home.id, best.teams.away.id, "high")
                return best, selection
        return None, None

    async def _cache_verified_aliases(
        self, candidates: TeamPairCandidates, selection: TeamPairSelection
    ) -> None:
        if self._alias_cache is None:
            return
        home = next(
            team for team in candidates.home_candidates if team.id == selection.home_team_id
        )
        away = next(
            team for team in candidates.away_candidates if team.id == selection.away_team_id
        )
        await self._alias_cache.put(
            alias_cache_key(candidates.home_team), TeamAlias(home.id, home.name)
        )
        await self._alias_cache.put(
            alias_cache_key(candidates.away_team), TeamAlias(away.id, away.name)
        )

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise RuntimeError("Fixture resolver clocks must be timezone-aware.")
        return now


def resolve_fixture(
    request: FixtureResolutionRequest,
    fixtures: tuple[ApiFixture, ...],
    *,
    now: datetime | None = None,
) -> ApiFixture:
    """Resolve one request, refusing low-confidence or ambiguous candidates."""
    reference_now = now or datetime.now(UTC)
    dated = (
        tuple(
            fixture
            for fixture in fixtures
            if request.kickoff is not None
            and abs(fixture.fixture.date - request.kickoff) <= MAX_KICKOFF_DIFFERENCE
        )
        if request.kickoff is not None
        else tuple(fixture for fixture in fixtures if fixture.fixture.date >= reference_now)
    )
    if request.fixture_id is not None:
        identified = tuple(fixture for fixture in dated if fixture.fixture.id == request.fixture_id)
        if len(identified) == 1:
            return identified[0]
        if len(identified) > 1:
            raise IntegrationError(
                f"API-Football returned fixture {request.fixture_id} more than once."
            )
        raise IntegrationError(
            f"Could not find API-Football fixture {request.fixture_id} near the supplied kickoff."
        )

    scored: list[tuple[float, float, ApiFixture]] = []
    for fixture in dated:
        home_score = team_name_similarity(request.home_team, fixture.teams.home.name)
        away_score = team_name_similarity(request.away_team, fixture.teams.away.name)
        if min(home_score, away_score) < MIN_TEAM_NAME_SIMILARITY:
            continue
        name_score = (home_score + away_score) / 2
        distance = (
            abs((fixture.fixture.date - request.kickoff).total_seconds())
            if request.kickoff is not None
            else (fixture.fixture.date - reference_now).total_seconds()
        )
        kickoff_score = (
            1 - (distance / MAX_KICKOFF_DIFFERENCE.total_seconds())
            if request.kickoff is not None
            else 0.0
        )
        combined_score = (name_score * 0.9) + (kickoff_score * 0.1)
        scored.append((combined_score, distance, fixture))

    if not scored:
        if request.kickoff is None:
            raise IntegrationError(
                f"Could not find the next {request.home_team} v {request.away_team} fixture. "
                "Check both team names or choose the optional match date."
            )
        raise IntegrationError(
            f"Could not resolve {request.home_team} v {request.away_team} in API-Football. "
            "Check the team names or remove the optional date to use the next fixture."
        )

    if request.kickoff is None:
        scored.sort(key=lambda item: (item[2].fixture.date, -item[0], item[2].fixture.id))
    else:
        scored.sort(key=lambda item: (-item[0], item[1], item[2].fixture.id))
    best_score, best_distance, best = scored[0]
    if len(scored) > 1:
        second_score, second_distance, _ = scored[1]
        similarly_timed = (
            abs(best_distance - second_distance) <= timedelta(minutes=30).total_seconds()
        )
        if best_score - second_score < AMBIGUITY_MARGIN and similarly_timed:
            raise IntegrationError(
                f"More than one fixture resembles {request.home_team} v {request.away_team}. "
                "Confirm the kickoff or supply its API-Football fixture ID."
            )
    return best


def team_names_match(first: str, second: str) -> bool:
    return team_name_similarity(first, second) >= MIN_TEAM_NAME_SIMILARITY


def team_name_similarity(first: str, second: str) -> float:
    """Return a 0..1 similarity score after football-specific normalization."""
    first_tokens = normalise_team_name(first)
    second_tokens = normalise_team_name(second)
    if not first_tokens or not second_tokens:
        return 0.0
    if first_tokens == second_tokens:
        return 1.0

    first_compact = "".join(first_tokens)
    second_compact = "".join(second_tokens)
    character_score = SequenceMatcher(None, first_compact, second_compact).ratio()
    sorted_character_score = SequenceMatcher(
        None,
        "".join(sorted(first_tokens)),
        "".join(sorted(second_tokens)),
    ).ratio()
    first_set = set(first_tokens)
    second_set = set(second_tokens)
    token_score = len(first_set & second_set) / len(first_set | second_set)
    return max(
        character_score,
        sorted_character_score,
        (sorted_character_score * 0.7) + (token_score * 0.3),
    )


def normalise_team_name(name: str) -> tuple[str, ...]:
    decomposed = unicodedata.normalize("NFKD", name.casefold())
    letters = "".join(char for char in decomposed if not unicodedata.combining(char))
    tokens = tuple(re.findall(r"[a-z0-9]+", letters))
    phrase = " ".join(tokens)
    if canonical := _TEAM_PHRASE_ALIASES.get(phrase):
        tokens = tuple(canonical.split())
    return tuple(
        _TEAM_TOKEN_ALIASES.get(token, token)
        for token in tokens
        if token not in _CLUB_TOKENS and not token.isdigit()
    )


def team_search_queries(name: str) -> tuple[str, ...]:
    """Build progressively broader provider searches without spending calls unnecessarily."""
    normalised = normalise_team_name(name)
    raw_key = " ".join(re.findall(r"[a-z0-9]+", name.casefold()))
    canonical_alias = _TEAM_PHRASE_ALIASES.get(raw_key)
    values = (
        [canonical_alias, name.strip()]
        if canonical_alias is not None
        else [name.strip(), " ".join(normalised)]
    )
    for token in normalised:
        if len(token) >= 3:
            values.append(token)
        if len(token) > 4:
            values.append(token[:4])
    unique: dict[str, str] = {}
    for value in values:
        if len(value) >= 3:
            unique.setdefault(value.casefold(), value)
    return tuple(unique.values())


def rank_team_candidates(name: str, teams: tuple[ApiTeam, ...]) -> tuple[ApiTeam, ...]:
    """Prefer close senior-team names while keeping lower-scored aliases available to AI."""
    unique = {team.id: team for team in teams}
    requested_secondary = _is_secondary_team(name)

    def score(team: ApiTeam) -> tuple[float, int]:
        similarity = team_name_similarity(name, team.name)
        penalty = 0.35 if _is_secondary_team(team.name) and not requested_secondary else 0.0
        return (similarity - penalty, -team.id)

    return tuple(sorted(unique.values(), key=score, reverse=True)[:MAX_TEAM_CANDIDATES])


def alias_cache_key(name: str) -> str:
    return " ".join(normalise_team_name(name))


def _is_secondary_team(name: str) -> bool:
    return _SECONDARY_TEAM_PATTERN.search(name) is not None


def _rank_dated_fixture_candidates(
    request: FixtureResolutionRequest, fixtures: tuple[ApiFixture, ...]
) -> tuple[ApiFixture, ...]:
    def score(fixture: ApiFixture) -> tuple[float, int]:
        home = team_name_similarity(request.home_team, fixture.teams.home.name)
        away = team_name_similarity(request.away_team, fixture.teams.away.name)
        return ((home + away) / 2, -fixture.fixture.id)

    return tuple(sorted(fixtures, key=score, reverse=True)[:MAX_DATED_FIXTURE_CANDIDATES])


def _candidates_from_fixtures(
    request_id: int,
    request: FixtureResolutionRequest,
    fixtures: tuple[ApiFixture, ...],
) -> TeamPairCandidates:
    home = rank_team_candidates(
        request.home_team, tuple(fixture.teams.home for fixture in fixtures)
    )
    away = rank_team_candidates(
        request.away_team, tuple(fixture.teams.away for fixture in fixtures)
    )
    pairs = tuple(
        dict.fromkeys((fixture.teams.home.id, fixture.teams.away.id) for fixture in fixtures)
    )
    return TeamPairCandidates(request_id, request.home_team, request.away_team, home, away, pairs)


def _verified_pair_fixture(
    request: FixtureResolutionRequest,
    selection: TeamPairSelection,
    fixtures: tuple[ApiFixture, ...],
    *,
    now: datetime,
) -> ApiFixture | None:
    matches = tuple(
        fixture
        for fixture in fixtures
        if fixture.teams.home.id == selection.home_team_id
        and fixture.teams.away.id == selection.away_team_id
        and (request.kickoff is not None or fixture.fixture.date >= now)
        and (
            request.kickoff is None
            or abs(fixture.fixture.date - request.kickoff) <= MAX_KICKOFF_DIFFERENCE
        )
    )
    if not matches:
        return None
    return min(
        matches,
        key=lambda fixture: (
            abs((fixture.fixture.date - request.kickoff).total_seconds())
            if request.kickoff is not None
            else fixture.fixture.date.timestamp(),
            fixture.fixture.id,
        ),
    )
