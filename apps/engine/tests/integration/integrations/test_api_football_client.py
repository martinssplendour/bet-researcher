import asyncio
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from bet_researcher.core.errors import IntegrationError
from bet_researcher.integrations.api_football_budget import ApiFootballBudget
from bet_researcher.integrations.api_football_cache import QueryValue
from bet_researcher.integrations.api_football_client import ApiFootballClient

pytestmark = pytest.mark.integration


def _envelope(
    response: list[dict[str, Any]], *, current: int = 1, total: int = 1
) -> dict[str, Any]:
    return {
        "get": "fixtures",
        "parameters": {},
        "errors": [],
        "results": len(response),
        "paging": {"current": current, "total": total},
        "response": response,
    }


def _fixture(*, fixture_id: int = 101, status: str = "FT") -> dict[str, Any]:
    goals: dict[str, int | None] = {"home": 2, "away": 1}
    if status == "NS":
        goals = {"home": None, "away": None}
    return {
        "fixture": {
            "id": fixture_id,
            "date": "2026-11-20T20:00:00+00:00",
            "status": {"short": status},
        },
        "league": {"id": 39, "season": 2026},
        "teams": {
            "home": {"id": 42, "name": "Arsenal"},
            "away": {"id": 49, "name": "Chelsea"},
        },
        "goals": goals,
    }


def _run_with_transport(
    test: Callable[[ApiFootballClient], Any], transport: httpx.MockTransport
) -> Any:
    async def run() -> Any:
        async with httpx.AsyncClient(transport=transport) as http_client:
            budget = ApiFootballBudget(daily_reserve=0)
            budget.record_status(daily_limit=100, current=0)
            client = ApiFootballClient(
                api_key=SecretStr("secret-key"),
                base_url="https://football.test",
                http_client=http_client,
                retry_delay_seconds=0,
                request_interval_seconds=0,
                budget=budget,
            )
            return await test(client)

    return asyncio.run(run())


def test_completed_matches_sends_auth_filters_and_maps_finished_fixtures() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-apisports-key"] == "secret-key"
        assert request.url.params["team"] == "42"
        assert request.url.params["season"] == "2026"
        return httpx.Response(
            200, json=_envelope([_fixture(), _fixture(fixture_id=102, status="NS")])
        )

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.completed_matches(team_id=42, season=2026)

    matches = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert len(matches) == 1
    assert matches[0].fixture_id == 101
    assert matches[0].home_team_id == 42
    assert matches[0].away_team_id == 49
    assert matches[0].home_goals == 2
    assert matches[0].away_goals == 1


def test_completed_fixture_events_are_loaded_for_multiple_ids_in_one_call() -> None:
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        assert request.url.path.endswith("/fixtures")
        assert request.url.params["ids"] == "101-102"
        first = _fixture(fixture_id=101)
        first["events"] = [
            {
                "time": {"elapsed": 45, "extra": 2},
                "team": {"id": 42, "name": "Arsenal"},
                "player": {"id": 9, "name": "Forward"},
                "assist": {"id": 10, "name": "Creator"},
                "type": "Goal",
                "detail": "Normal Goal",
            }
        ]
        return httpx.Response(
            200,
            json=_envelope([first, _fixture(fixture_id=102)]),
        )

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.completed_fixtures_with_events((101, 102))

    fixtures = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert requests == 1
    assert [fixture.fixture.id for fixture in fixtures] == [101, 102]
    assert fixtures[0].events[0].time.elapsed == 45
    assert fixtures[0].events[0].time.extra == 2
    assert fixtures[0].events[0].team.id == 42
    assert fixtures[0].events[0].player is not None
    assert fixtures[0].events[0].player.name == "Forward"


def test_player_statistics_follow_every_page() -> None:
    pages_seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        pages_seen.append(page)
        player_id = 1000 + page
        response = [
            {
                "player": {"id": player_id, "name": f"Player {page}"},
                "statistics": [
                    {
                        "games": {"minutes": 900, "position": "Attacker", "rating": "7.2"},
                        "goals": {"total": 8, "assists": 3},
                    }
                ],
            }
        ]
        return httpx.Response(200, json=_envelope(response, current=page, total=2))

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.season_players(team_id=42, league_id=39, season=2026)

    players = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert pages_seen == [1, 2]
    assert [player.player.id for player in players] == [1001, 1002]
    assert players[0].statistics[0].goals.total == 8
    assert players[0].statistics[0].goals.assists == 3


def test_lineups_and_injuries_are_validated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/fixtures/lineups"):
            response = [
                {
                    "team": {"id": 42, "name": "Arsenal"},
                    "formation": "4-3-3",
                    "coach": {"id": 7, "name": "Coach"},
                    "startXI": [
                        {
                            "player": {
                                "id": 9,
                                "name": "Forward",
                                "number": 9,
                                "pos": "F",
                                "grid": "1:1",
                            }
                        }
                    ],
                    "substitutes": [],
                }
            ]
        else:
            response = [
                {
                    "player": {
                        "id": 9,
                        "name": "Forward",
                        "type": "Missing Fixture",
                        "reason": "Hamstring",
                    },
                    "team": {"id": 42, "name": "Arsenal"},
                    "fixture": {"id": 101},
                    "league": {"id": 39, "season": 2026},
                }
            ]
        return httpx.Response(200, json=_envelope(response))

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.lineups(101), await client.injuries(101)

    lineups, injuries = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert lineups[0].formation == "4-3-3"
    assert lineups[0].starting_xi[0].player.id == 9
    assert injuries[0].player.reason == "Hamstring"
    assert injuries[0].fixture.id == 101


def test_retryable_response_is_retried() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"message": "rate limited"})
        return httpx.Response(200, json=_envelope([_fixture()]))

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.completed_matches(team_id=42, season=2026)

    matches = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert attempts == 2
    assert matches[0].fixture_id == 101


def test_api_errors_raise_without_exposing_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = _envelope([])
        payload["errors"] = {"token": "Invalid API key"}
        return httpx.Response(200, json=payload)

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.completed_matches(team_id=42, season=2026)

    with pytest.raises(IntegrationError) as error:
        _run_with_transport(exercise, httpx.MockTransport(handler))

    assert "Invalid API key" in str(error.value)
    assert "secret-key" not in str(error.value)


def test_invalid_response_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.completed_matches(team_id=42, season=2026)

    with pytest.raises(IntegrationError, match="invalid response"):
        _run_with_transport(exercise, httpx.MockTransport(handler))


def test_date_lookup_and_fixture_endpoints_are_free_plan_compatible() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/teams"):
            assert request.url.params["search"] == "Arsenal"
            return httpx.Response(
                200,
                json=_envelope([{"team": {"id": 42, "name": "Arsenal"}}]),
            )
        if request.url.path.endswith("/injuries"):
            assert request.url.params["fixture"] in {"101", "102"}
            return httpx.Response(200, json=_envelope([]))
        if request.url.params.get("ids"):
            assert request.url.params["ids"] == "101-102"
        elif request.url.params.get("next"):
            assert request.url.params["team"] == "42"
            assert request.url.params["next"] == "50"
            assert request.url.params["timezone"] == "Europe/London"
        else:
            assert request.url.params["date"] == "2026-11-20"
            assert request.url.params["timezone"] == "Europe/London"
            assert request.url.params["league"] == "39"
            assert request.url.params["season"] == "2026"
        return httpx.Response(200, json=_envelope([_fixture()]))

    async def exercise(client: ApiFootballClient) -> Any:
        return (
            await client.fixtures_on_date(date(2026, 11, 20), league_id=39, season=2026),
            await client.search_teams("Arsenal"),
            await client.upcoming_fixtures(42),
            await client.fixtures_by_ids((101, 102)),
            await client.injuries_for_fixtures((101, 102)),
        )

    fixtures, teams, upcoming, batch, injuries = _run_with_transport(
        exercise, httpx.MockTransport(handler)
    )

    assert fixtures[0].fixture.id == 101
    assert teams[0].id == 42
    assert upcoming[0].fixture.id == 101
    assert batch[0].fixture.id == 101
    assert injuries == ()
    assert paths[:4] == ["/fixtures", "/teams", "/fixtures", "/fixtures"]
    assert paths[4:] == ["/injuries", "/injuries"]


def test_head_to_head_filters_finished_fixtures() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/fixtures/headtohead")
        assert request.url.params["h2h"] == "42-49"
        assert request.url.params["last"] == "5"
        return httpx.Response(
            200,
            json=_envelope([_fixture(), _fixture(fixture_id=102, status="NS")]),
        )

    async def exercise(client: ApiFootballClient) -> Any:
        return await client.head_to_head(team_a_id=42, team_b_id=49, last=5)

    matches = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert [match.fixture_id for match in matches] == [101]


def test_standings_team_statistics_and_odds_are_validated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/standings"):
            response = [
                {
                    "league": {
                        "id": 39,
                        "season": 2026,
                        "standings": [
                            [
                                {
                                    "rank": 1,
                                    "team": {"id": 42, "name": "Arsenal"},
                                    "points": 30,
                                    "goalsDiff": 18,
                                    "group": "Premier League",
                                }
                            ]
                        ],
                    }
                }
            ]
            return httpx.Response(200, json=_envelope(response))
        if request.url.path.endswith("/teams/statistics"):
            payload = _envelope([])
            payload["results"] = 1
            payload["response"] = {
                "league": {"id": 39, "season": 2026},
                "team": {"id": 42, "name": "Arsenal"},
                "form": "WWDWW",
                "fixtures": {
                    "played": {"home": 5, "away": 5, "total": 10},
                    "wins": {"home": 4, "away": 3, "total": 7},
                    "draws": {"home": 1, "away": 1, "total": 2},
                    "loses": {"home": 0, "away": 1, "total": 1},
                },
                "goals": {
                    "for": {
                        "total": {"home": 12, "away": 9, "total": 21},
                        "average": {"home": "2.4", "away": "1.8", "total": "2.1"},
                    },
                    "against": {
                        "total": {"home": 3, "away": 5, "total": 8},
                        "average": {"home": "0.6", "away": "1.0", "total": "0.8"},
                    },
                },
            }
            return httpx.Response(200, json=payload)
        response = [
            {
                "league": {"id": 39, "season": 2026},
                "fixture": {"id": 101, "date": "2026-11-20T20:00:00+00:00"},
                "update": "2026-11-19T10:00:00+00:00",
                "bookmakers": [
                    {
                        "id": 8,
                        "name": "Bookmaker",
                        "bets": [
                            {
                                "id": 5,
                                "name": "Goals Over/Under",
                                "values": [
                                    {"value": "Over 2.5", "odd": "1.90"},
                                    {"value": "Under 2.5", "odd": "1.95"},
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
        return httpx.Response(200, json=_envelope(response))

    async def exercise(client: ApiFootballClient) -> Any:
        return (
            await client.standings(league_id=39, season=2026),
            await client.team_statistics(team_id=42, league_id=39, season=2026),
            await client.prematch_odds(101, bet_id=5),
        )

    standings, statistics, odds = _run_with_transport(exercise, httpx.MockTransport(handler))

    assert standings[0].league.standings[0][0].goals_difference == 18
    assert statistics.goals.for_.average.total == "2.1"
    assert odds[0].bookmakers[0].bets[0].values[0].odd == "1.90"


def test_daily_reserve_stops_counted_request_after_free_status_check() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        assert request.url.path.endswith("/status")
        return httpx.Response(
            200,
            json={
                "get": "status",
                "parameters": [],
                "errors": [],
                "results": 1,
                "response": {
                    "account": {
                        "firstname": "Test",
                        "lastname": "User",
                        "email": "test@example.com",
                    },
                    "subscription": {"plan": "Free", "active": True},
                    "requests": {"current": 85, "limit_day": 100},
                },
            },
        )

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            client = ApiFootballClient(
                api_key=SecretStr("secret-key"),
                base_url="https://football.test",
                http_client=http_client,
                request_interval_seconds=0,
            )
            await client.completed_matches(team_id=42, season=2026)

    with pytest.raises(IntegrationError, match="daily reserve reached"):
        asyncio.run(run())

    assert paths == ["/status"]


def test_cache_hit_spends_no_quota_and_opens_no_network_connection() -> None:
    class Cache:
        async def get(
            self, endpoint: str, parameters: Mapping[str, QueryValue]
        ) -> dict[str, Any] | None:
            return _envelope([_fixture()])

        async def put(
            self,
            endpoint: str,
            parameters: Mapping[str, QueryValue],
            payload: dict[str, Any],
            *,
            ttl: timedelta,
        ) -> None:
            raise AssertionError("A cache hit must not be written again.")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("A cache hit must not reach API-Football.")

    async def run() -> tuple[Any, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            client = ApiFootballClient(
                api_key=SecretStr("secret-key"),
                base_url="https://football.test",
                http_client=http_client,
                request_interval_seconds=0,
                cache=Cache(),
            )
            matches = await client.completed_matches(team_id=42, season=2026)
            return matches, client.quota

    matches, quota = asyncio.run(run())

    assert matches[0].fixture_id == 101
    assert quota is None
