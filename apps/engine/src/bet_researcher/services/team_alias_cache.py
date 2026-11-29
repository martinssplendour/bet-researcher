"""Reusable team-name resolutions stored in the shared PostgreSQL cache.

These rows are football metadata, not user research. A cached alias is only a hint: the
fixture resolver still verifies that the selected provider IDs play the requested fixture.
"""

from dataclasses import dataclass
from datetime import timedelta

from bet_researcher.integrations.api_football_cache import ApiFootballResponseCache

TEAM_ALIAS_CACHE_ENDPOINT = "internal/team-alias"
TEAM_ALIAS_CACHE_TTL = timedelta(days=180)


@dataclass(frozen=True, slots=True)
class TeamAlias:
    team_id: int
    canonical_name: str


class PostgresTeamAliasCache:
    """Store durable alias hints through the existing PostgreSQL JSON cache."""

    def __init__(self, cache: ApiFootballResponseCache) -> None:
        self._cache = cache

    async def get(self, alias_key: str) -> TeamAlias | None:
        payload = await self._cache.get(TEAM_ALIAS_CACHE_ENDPOINT, {"alias": alias_key})
        if payload is None:
            return None
        team_id = payload.get("team_id")
        canonical_name = payload.get("canonical_name")
        if not isinstance(team_id, int) or team_id <= 0 or not isinstance(canonical_name, str):
            return None
        if not canonical_name.strip():
            return None
        return TeamAlias(team_id=team_id, canonical_name=canonical_name)

    async def put(self, alias_key: str, alias: TeamAlias) -> None:
        await self._cache.put(
            TEAM_ALIAS_CACHE_ENDPOINT,
            {"alias": alias_key},
            {"team_id": alias.team_id, "canonical_name": alias.canonical_name},
            ttl=TEAM_ALIAS_CACHE_TTL,
        )
