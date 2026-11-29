"""PostgreSQL-backed raw-response cache for API-Football."""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from bet_researcher.integrations.api_football_cache import QueryValue
from bet_researcher.repositories.api_football_cache_row import ApiFootballCacheRow
from bet_researcher.repositories.database import SessionFactory, transactional_session


class ApiFootballCacheRepository:
    """Serve fresh provider payloads without spending another API request."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, endpoint: str, parameters: Mapping[str, QueryValue]
    ) -> dict[str, Any] | None:
        key = self.cache_key(endpoint, parameters)
        statement = select(ApiFootballCacheRow.payload).where(
            ApiFootballCacheRow.cache_key == key,
            ApiFootballCacheRow.expires_at > datetime.now(UTC),
        )
        return await self._session.scalar(statement)

    async def put(
        self,
        endpoint: str,
        parameters: Mapping[str, QueryValue],
        payload: dict[str, Any],
        *,
        ttl: timedelta,
    ) -> None:
        if ttl <= timedelta(0):
            raise ValueError("Cache TTL must be positive.")
        now = datetime.now(UTC)
        await self.purge_expired(now=now)
        values = {
            "cache_key": self.cache_key(endpoint, parameters),
            "endpoint": endpoint,
            "parameters": dict(parameters),
            "payload": payload,
            "fetched_at": now,
            "expires_at": now + ttl,
        }
        statement = insert(ApiFootballCacheRow).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=[ApiFootballCacheRow.cache_key],
            set_={
                "endpoint": statement.excluded.endpoint,
                "parameters": statement.excluded.parameters,
                "payload": statement.excluded.payload,
                "fetched_at": statement.excluded.fetched_at,
                "expires_at": statement.excluded.expires_at,
            },
        )
        await self._session.execute(statement)

    async def purge_expired(self, *, now: datetime | None = None) -> int:
        result = cast(
            CursorResult[Any],
            await self._session.execute(
                delete(ApiFootballCacheRow).where(
                    ApiFootballCacheRow.expires_at <= (now or datetime.now(UTC))
                )
            ),
        )
        return result.rowcount or 0

    @staticmethod
    def cache_key(endpoint: str, parameters: Mapping[str, QueryValue]) -> str:
        canonical = json.dumps(
            {"endpoint": endpoint, "parameters": dict(parameters)},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class DatabaseApiFootballCache:
    """Session-safe cache facade for the process-wide API-Football client."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def get(
        self, endpoint: str, parameters: Mapping[str, QueryValue]
    ) -> dict[str, Any] | None:
        async with transactional_session(self._sessions) as session:
            return await ApiFootballCacheRepository(session).get(endpoint, parameters)

    async def put(
        self,
        endpoint: str,
        parameters: Mapping[str, QueryValue],
        payload: dict[str, Any],
        *,
        ttl: timedelta,
    ) -> None:
        async with transactional_session(self._sessions) as session:
            await ApiFootballCacheRepository(session).put(endpoint, parameters, payload, ttl=ttl)
