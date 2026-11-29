import asyncio
from datetime import timedelta
from typing import Any

import pytest

from bet_researcher.services.team_alias_cache import (
    TEAM_ALIAS_CACHE_ENDPOINT,
    TEAM_ALIAS_CACHE_TTL,
    PostgresTeamAliasCache,
    TeamAlias,
)

pytestmark = pytest.mark.unit


class Cache:
    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self.payload = payload
        self.puts: list[tuple[str, dict[str, str | int], dict[str, Any], timedelta]] = []

    async def get(self, endpoint: str, parameters: dict[str, str | int]) -> dict[str, Any] | None:
        assert endpoint == TEAM_ALIAS_CACHE_ENDPOINT
        assert parameters == {"alias": "athletic bilbao"}
        return self.payload

    async def put(
        self,
        endpoint: str,
        parameters: dict[str, str | int],
        payload: dict[str, Any],
        *,
        ttl: timedelta,
    ) -> None:
        self.puts.append((endpoint, parameters, payload, ttl))


def test_round_trips_reusable_alias_metadata() -> None:
    cache = Cache({"team_id": 531, "canonical_name": "Athletic Club"})
    aliases = PostgresTeamAliasCache(cache)

    found = asyncio.run(aliases.get("athletic bilbao"))
    asyncio.run(aliases.put("athletic bilbao", TeamAlias(531, "Athletic Club")))

    assert found == TeamAlias(531, "Athletic Club")
    assert cache.puts == [
        (
            TEAM_ALIAS_CACHE_ENDPOINT,
            {"alias": "athletic bilbao"},
            {"team_id": 531, "canonical_name": "Athletic Club"},
            TEAM_ALIAS_CACHE_TTL,
        )
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"team_id": "531", "canonical_name": "Athletic Club"},
        {"team_id": 531, "canonical_name": ""},
    ],
)
def test_rejects_malformed_cached_alias(payload: dict[str, Any]) -> None:
    found = asyncio.run(PostgresTeamAliasCache(Cache(payload)).get("athletic bilbao"))

    assert found is None
