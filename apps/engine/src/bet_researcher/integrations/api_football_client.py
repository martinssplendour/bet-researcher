"""Async API-Football client for historical fixtures, players, lineups and injuries."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, timedelta
from time import monotonic
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from bet_researcher.core.errors import IntegrationError
from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.integrations.api_football_analysis_models import (
    ApiFixtureOdds,
    ApiObjectEnvelope,
    ApiStandings,
    ApiStatus,
    ApiTeamStatistics,
)
from bet_researcher.integrations.api_football_budget import (
    ApiFootballBudget,
    ApiFootballQuota,
)
from bet_researcher.integrations.api_football_cache import (
    ApiFootballResponseCache,
    QueryValue,
    cache_ttl,
)
from bet_researcher.integrations.api_football_models import (
    ApiEnvelope,
    ApiFixture,
    ApiFixturePlayers,
    ApiInjury,
    ApiLineup,
    ApiPlayerStatistics,
    ApiTeam,
    ApiTeamSearchResult,
)

API_KEY_HEADER = "x-apisports-key"
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_RETRY_DELAY_SECONDS = 0.5
DEFAULT_REQUEST_INTERVAL_SECONDS = 6.1
DEFAULT_DAILY_RESERVE = 15
DEFAULT_TIMEZONE = "Europe/London"
COMPLETED_EVENTS_CACHE_TTL = timedelta(days=3650)
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

type Sleeper = Callable[[float], Awaitable[None]]
type Clock = Callable[[], float]


class ApiFootballClient:
    """Validated access to the API-Football endpoints used by the model."""

    def __init__(
        self,
        *,
        api_key: SecretStr,
        base_url: str,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
        request_interval_seconds: float = DEFAULT_REQUEST_INTERVAL_SECONDS,
        daily_reserve: int = DEFAULT_DAILY_RESERVE,
        budget: ApiFootballBudget | None = None,
        cache: ApiFootballResponseCache | None = None,
        sleeper: Sleeper = asyncio.sleep,
        clock: Clock = monotonic,
    ) -> None:
        if not base_url.strip():
            raise ValueError("API-Football base URL cannot be blank.")
        if (
            timeout_seconds <= 0
            or max_attempts < 1
            or retry_delay_seconds < 0
            or request_interval_seconds < 0
        ):
            raise ValueError("API-Football timing and retry settings are invalid.")
        self._api_key = api_key.get_secret_value()
        self._base_url = base_url.rstrip("/")
        self._http_client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_http_client = http_client is None
        self._timeout_seconds = timeout_seconds
        self._max_attempts = max_attempts
        self._retry_delay_seconds = retry_delay_seconds
        self._request_interval_seconds = request_interval_seconds
        self._budget = budget or ApiFootballBudget(daily_reserve=daily_reserve)
        self._cache = cache
        self._sleeper = sleeper
        self._clock = clock
        self._request_lock = asyncio.Lock()
        self._quota_lock = asyncio.Lock()
        self._singleflight_guard = asyncio.Lock()
        self._singleflight: dict[tuple[str, tuple[tuple[str, QueryValue], ...]], asyncio.Lock] = {}
        self._last_request_at: float | None = None

    @property
    def quota(self) -> ApiFootballQuota | None:
        """Return the most recent provider quota snapshot."""
        return self._budget.quota

    async def __aenter__(self) -> "ApiFootballClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close an internally created HTTP client."""
        if self._owns_http_client:
            await self._http_client.aclose()

    async def status(self) -> ApiStatus:
        """Refresh account usage; API-Football does not charge this against daily quota."""
        payload = await self._request_uncached("status", {}, counted=False)
        status = self._parse_object(ApiObjectEnvelope[ApiStatus], payload).response
        self._budget.record_status(
            daily_limit=status.requests.limit_day,
            current=status.requests.current,
        )
        return status

    async def fixtures_on_date(
        self,
        match_date: date,
        *,
        league_id: int | None = None,
        season: int | None = None,
        team_id: int | None = None,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> tuple[ApiFixture, ...]:
        """Fetch one date once, optionally narrowed by league or team."""
        if not timezone.strip():
            raise ValueError("timezone cannot be blank.")
        params: dict[str, QueryValue] = {
            "date": match_date.isoformat(),
            "timezone": timezone,
        }
        if (league_id is None) != (season is None):
            raise ValueError("league_id and season must be supplied together.")
        if league_id is not None and season is not None:
            self._require_positive(league_id, "league_id")
            self._require_positive(season, "season")
            params["league"] = league_id
            params["season"] = season
        if team_id is not None:
            self._require_positive(team_id, "team_id")
            params["team"] = team_id
        return await self._fixtures(params)

    async def search_teams(self, query: str) -> tuple[ApiTeam, ...]:
        """Return provider teams resembling a name fragment (minimum three characters)."""
        search = query.strip()
        if len(search) < 3:
            raise ValueError("Team searches require at least three characters.")
        payload = await self._request("teams", {"search": search})
        results = self._parse(ApiEnvelope[ApiTeamSearchResult], payload).response
        return tuple(result.team for result in results)

    async def upcoming_fixtures(
        self,
        team_id: int,
        *,
        count: int = 50,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> tuple[ApiFixture, ...]:
        """Return a team's next scheduled fixtures in chronological order."""
        self._require_positive(team_id, "team_id")
        if not 1 <= count <= 50:
            raise ValueError("count must be between 1 and 50.")
        if not timezone.strip():
            raise ValueError("timezone cannot be blank.")
        return await self._fixtures({"team": team_id, "next": count, "timezone": timezone})

    async def upcoming_fixture(
        self,
        *,
        home_team_id: int,
        away_team_id: int,
        match_date: date,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> ApiFixture | None:
        """Resolve two known teams with one date-and-home-team request."""
        self._require_positive(home_team_id, "home_team_id")
        self._require_positive(away_team_id, "away_team_id")
        fixtures = await self.fixtures_on_date(
            match_date,
            team_id=home_team_id,
            timezone=timezone,
        )
        matches = tuple(
            fixture
            for fixture in fixtures
            if fixture.teams.home.id == home_team_id and fixture.teams.away.id == away_team_id
        )
        if len(matches) > 1:
            raise IntegrationError("API-Football returned multiple fixtures for the same teams.")
        return matches[0] if matches else None

    async def fixtures_by_ids(self, fixture_ids: tuple[int, ...]) -> tuple[ApiFixture, ...]:
        """Load up to 20 fixtures in one provider call."""
        self._validate_ids(fixture_ids, "fixture_ids")
        return await self._fixtures({"ids": "-".join(str(value) for value in fixture_ids)})

    async def completed_fixtures_with_events(
        self, fixture_ids: tuple[int, ...]
    ) -> tuple[ApiFixture, ...]:
        """Load up to 20 completed fixtures with event timelines in one durable cached call."""
        self._validate_ids(fixture_ids, "fixture_ids")
        params = {"ids": "-".join(str(value) for value in fixture_ids)}
        payload = await self._request(
            "fixtures",
            params,
            ttl=COMPLETED_EVENTS_CACHE_TTL,
        )
        return self._parse(ApiEnvelope[ApiFixture], payload).response

    async def head_to_head(
        self,
        *,
        team_a_id: int,
        team_b_id: int,
        last: int = 10,
    ) -> tuple[MatchRecord, ...]:
        """Provider fallback when stored completed fixtures cannot satisfy head-to-head."""
        self._require_positive(team_a_id, "team_a_id")
        self._require_positive(team_b_id, "team_b_id")
        if not 1 <= last <= 100:
            raise ValueError("last must be between 1 and 100.")
        fixtures = await self._fixtures_endpoint(
            "fixtures/headtohead",
            {
                "h2h": f"{team_a_id}-{team_b_id}",
                "last": last,
                "status": "FT-AET-PEN-AWD-WO",
            },
        )
        return tuple(
            match for fixture in fixtures if (match := fixture.to_match_record()) is not None
        )

    async def standings(
        self, *, league_id: int, season: int, team_id: int | None = None
    ) -> tuple[ApiStandings, ...]:
        """Return league standings, cached because the provider recommends daily calls."""
        self._require_positive(league_id, "league_id")
        self._require_positive(season, "season")
        params: dict[str, QueryValue] = {"league": league_id, "season": season}
        if team_id is not None:
            self._require_positive(team_id, "team_id")
            params["team"] = team_id
        payload = await self._request("standings", params)
        return self._parse(ApiEnvelope[ApiStandings], payload).response

    async def team_statistics(
        self,
        *,
        team_id: int,
        league_id: int,
        season: int,
        through_date: date | None = None,
    ) -> ApiTeamStatistics:
        """Return one team's season summary, optionally frozen at a historical date."""
        for value, name in (
            (team_id, "team_id"),
            (league_id, "league_id"),
            (season, "season"),
        ):
            self._require_positive(value, name)
        params: dict[str, QueryValue] = {
            "team": team_id,
            "league": league_id,
            "season": season,
        }
        if through_date is not None:
            params["date"] = through_date.isoformat()
        payload = await self._request("teams/statistics", params)
        return self._parse_object(ApiObjectEnvelope[ApiTeamStatistics], payload).response

    async def prematch_odds(
        self,
        fixture_id: int,
        *,
        bookmaker_id: int | None = None,
        bet_id: int | None = None,
    ) -> tuple[ApiFixtureOdds, ...]:
        """Return every odds page for one fixture; snapshots remain cached for three hours."""
        self._require_positive(fixture_id, "fixture_id")
        params: dict[str, QueryValue] = {"fixture": fixture_id}
        if bookmaker_id is not None:
            self._require_positive(bookmaker_id, "bookmaker_id")
            params["bookmaker"] = bookmaker_id
        if bet_id is not None:
            self._require_positive(bet_id, "bet_id")
            params["bet"] = bet_id
        values: list[ApiFixtureOdds] = []
        page = 1
        while True:
            payload = await self._request("odds", {**params, "page": page})
            envelope = self._parse(ApiEnvelope[ApiFixtureOdds], payload)
            values.extend(envelope.response)
            if envelope.paging.current >= envelope.paging.total:
                return tuple(values)
            page += 1

    async def completed_matches(
        self,
        *,
        season: int,
        team_id: int | None = None,
        league_id: int | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> tuple[MatchRecord, ...]:
        """Return only completed fixtures for a team or league and season."""
        self._require_positive(season, "season")
        if team_id is None and league_id is None:
            raise ValueError("A team or league is required when fetching fixtures.")
        params: dict[str, QueryValue] = {"season": season}
        if team_id is not None:
            self._require_positive(team_id, "team_id")
            params["team"] = team_id
        if league_id is not None:
            self._require_positive(league_id, "league_id")
            params["league"] = league_id
        if from_date is not None:
            params["from"] = from_date.isoformat()
        if to_date is not None:
            params["to"] = to_date.isoformat()
        fixtures = await self._fixtures(params)
        return tuple(
            match for fixture in fixtures if (match := fixture.to_match_record()) is not None
        )

    async def lineups(self, fixture_id: int) -> tuple[ApiLineup, ...]:
        """Return the recorded starting elevens and substitutes for a fixture."""
        self._require_positive(fixture_id, "fixture_id")
        payload = await self._request("fixtures/lineups", {"fixture": fixture_id})
        return self._parse(ApiEnvelope[ApiLineup], payload).response

    async def fixture_players(self, fixture_id: int) -> tuple[ApiFixturePlayers, ...]:
        """Return the match-level player performances for both teams."""
        self._require_positive(fixture_id, "fixture_id")
        payload = await self._request("fixtures/players", {"fixture": fixture_id})
        return self._parse(ApiEnvelope[ApiFixturePlayers], payload).response

    async def injuries(self, fixture_id: int) -> tuple[ApiInjury, ...]:
        """Return the provider's missing and questionable players for a fixture."""
        self._require_positive(fixture_id, "fixture_id")
        payload = await self._request("injuries", {"fixture": fixture_id})
        return self._parse(ApiEnvelope[ApiInjury], payload).response

    async def injuries_for_fixtures(self, fixture_ids: tuple[int, ...]) -> tuple[ApiInjury, ...]:
        """Load injuries concurrently with free-plan-compatible fixture queries."""
        self._validate_ids(fixture_ids, "fixture_ids")
        batches = await asyncio.gather(
            *(self.injuries(fixture_id) for fixture_id in fixture_ids),
        )
        return tuple(injury for batch in batches for injury in batch)

    async def season_players(
        self, *, team_id: int, league_id: int, season: int
    ) -> tuple[ApiPlayerStatistics, ...]:
        """Return every page of season statistics for a team's players."""
        for value, name in (
            (team_id, "team_id"),
            (league_id, "league_id"),
            (season, "season"),
        ):
            self._require_positive(value, name)
        base_params: dict[str, QueryValue] = {
            "team": team_id,
            "league": league_id,
            "season": season,
        }
        players: list[ApiPlayerStatistics] = []
        page = 1
        while True:
            payload = await self._request("players", {**base_params, "page": page})
            envelope = self._parse(ApiEnvelope[ApiPlayerStatistics], payload)
            players.extend(envelope.response)
            if envelope.paging.current >= envelope.paging.total:
                return tuple(players)
            page += 1

    async def _fixtures(self, params: Mapping[str, QueryValue]) -> tuple[ApiFixture, ...]:
        return await self._fixtures_endpoint("fixtures", params)

    async def _fixtures_endpoint(
        self, endpoint: str, params: Mapping[str, QueryValue]
    ) -> tuple[ApiFixture, ...]:
        payload = await self._request(endpoint, params)
        return self._parse(ApiEnvelope[ApiFixture], payload).response

    async def _request(
        self,
        endpoint: str,
        params: Mapping[str, QueryValue],
        *,
        ttl: timedelta | None = None,
    ) -> dict[str, Any]:
        key = (endpoint, tuple(sorted(params.items())))
        async with self._singleflight_guard:
            lock = self._singleflight.setdefault(key, asyncio.Lock())
        async with lock:
            # Recheck inside the per-query lock: another match may have filled the
            # shared Postgres cache while this task was waiting.
            if self._cache is not None:
                cached = await self._cache.get(endpoint, params)
                if cached is not None:
                    return cached

            await self._ensure_budget()
            self._budget.ensure_available()
            payload = await self._request_uncached(endpoint, params, counted=True)
            if self._cache is not None:
                await self._cache.put(
                    endpoint,
                    params,
                    payload,
                    ttl=ttl or cache_ttl(endpoint),
                )
            return payload

    async def _ensure_budget(self) -> None:
        if self._budget.quota is not None:
            return
        async with self._quota_lock:
            if self._budget.quota is None:
                await self.status()

    async def _request_uncached(
        self,
        endpoint: str,
        params: Mapping[str, QueryValue],
        *,
        counted: bool,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            if counted and attempt > 1:
                self._budget.ensure_available()
            try:
                response = await self._send(endpoint, params)
            except httpx.TransportError as error:
                last_error = error
                if attempt < self._max_attempts:
                    await self._wait(attempt)
                    continue
                raise IntegrationError("API-Football could not be reached.") from error

            if counted:
                self._budget.record_headers(response.headers)
            if response.status_code in RETRYABLE_STATUS_CODES and attempt < self._max_attempts:
                await self._wait(attempt)
                continue
            if response.is_error:
                raise IntegrationError(
                    f"API-Football returned HTTP {response.status_code} for {endpoint}."
                )
            try:
                payload = response.json()
            except ValueError as error:
                raise IntegrationError("API-Football returned an invalid response.") from error
            if not isinstance(payload, dict):
                raise IntegrationError("API-Football returned an invalid response.")
            errors = payload.get("errors")
            if errors:
                raise IntegrationError(
                    f"API-Football rejected the request: {self._format_errors(errors)}"
                )
            return payload
        raise IntegrationError("API-Football could not be reached.") from last_error

    async def _send(self, endpoint: str, params: Mapping[str, QueryValue]) -> httpx.Response:
        async with self._request_lock:
            if self._last_request_at is not None:
                elapsed = self._clock() - self._last_request_at
                delay = self._request_interval_seconds - elapsed
                if delay > 0:
                    await self._sleeper(delay)
            response = await self._http_client.get(
                f"{self._base_url}/{endpoint}",
                params=params,
                headers={API_KEY_HEADER: self._api_key},
                timeout=self._timeout_seconds,
            )
            self._last_request_at = self._clock()
            return response

    async def _wait(self, attempt: int) -> None:
        await self._sleeper(self._retry_delay_seconds * attempt)

    @staticmethod
    def _parse[ResponseT](
        model: type[ApiEnvelope[ResponseT]], payload: dict[str, Any]
    ) -> ApiEnvelope[ResponseT]:
        try:
            return model.model_validate(payload)
        except ValidationError as error:
            raise IntegrationError("API-Football returned an invalid response.") from error

    @staticmethod
    def _parse_object[ResponseT](
        model: type[ApiObjectEnvelope[ResponseT]], payload: dict[str, Any]
    ) -> ApiObjectEnvelope[ResponseT]:
        try:
            return model.model_validate(payload)
        except ValidationError as error:
            raise IntegrationError("API-Football returned an invalid response.") from error

    @staticmethod
    def _format_errors(errors: object) -> str:
        if isinstance(errors, dict):
            return "; ".join(str(message) for message in errors.values())
        if isinstance(errors, list):
            return "; ".join(str(message) for message in errors)
        return str(errors)

    @staticmethod
    def _require_positive(value: int, name: str) -> None:
        if value <= 0:
            raise ValueError(f"{name} must be positive.")

    @classmethod
    def _validate_ids(cls, values: tuple[int, ...], name: str) -> None:
        if not values or len(values) > 20:
            raise ValueError(f"{name} must contain between 1 and 20 ids.")
        if len(set(values)) != len(values):
            raise ValueError(f"{name} must not contain duplicates.")
        for value in values:
            cls._require_positive(value, name)
