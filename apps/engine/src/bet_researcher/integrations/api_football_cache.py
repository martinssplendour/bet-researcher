"""Cache contract and endpoint-specific freshness policy for API-Football."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any, Protocol

type QueryValue = str | int


class ApiFootballResponseCache(Protocol):
    """Persistent raw-response cache implemented by the PostgreSQL repository."""

    async def get(
        self, endpoint: str, parameters: Mapping[str, QueryValue]
    ) -> dict[str, Any] | None: ...

    async def put(
        self,
        endpoint: str,
        parameters: Mapping[str, QueryValue],
        payload: dict[str, Any],
        *,
        ttl: timedelta,
    ) -> None: ...


DEFAULT_CACHE_TTL = timedelta(hours=12)
CACHE_TTLS = {
    "fixtures": timedelta(hours=12),
    "fixtures/headtohead": timedelta(days=1),
    "fixtures/lineups": timedelta(hours=12),
    # This endpoint is used only for completed fixtures. Those player performances
    # never change, so keep them as reusable football history instead of spending
    # another provider request on every research job.
    "fixtures/players": timedelta(days=3650),
    "injuries": timedelta(hours=4),
    "odds": timedelta(hours=3),
    "players": timedelta(days=1),
    "standings": timedelta(hours=12),
    "teams": timedelta(days=7),
    "teams/statistics": timedelta(hours=12),
}


def cache_ttl(endpoint: str) -> timedelta:
    return CACHE_TTLS.get(endpoint, DEFAULT_CACHE_TTL)
