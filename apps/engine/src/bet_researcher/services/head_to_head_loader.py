"""Load head-to-head evidence from PostgreSQL before spending API quota."""

from datetime import datetime
from typing import Protocol

from bet_researcher.domain.match_record import MatchRecord


class HeadToHeadStore(Protocol):
    async def head_to_head(
        self,
        team_a_id: int,
        team_b_id: int,
        *,
        before: datetime | None = None,
        limit: int = 10,
    ) -> tuple[MatchRecord, ...]: ...

    async def upsert_many(self, matches: tuple[MatchRecord, ...]) -> int: ...


class HeadToHeadSource(Protocol):
    async def head_to_head(
        self,
        *,
        team_a_id: int,
        team_b_id: int,
        last: int = 10,
    ) -> tuple[MatchRecord, ...]: ...


async def load_head_to_head(
    store: HeadToHeadStore,
    source: HeadToHeadSource,
    *,
    team_a_id: int,
    team_b_id: int,
    before: datetime,
    limit: int = 10,
) -> tuple[MatchRecord, ...]:
    """Use complete local history; call and backfill the provider only on a cache miss."""
    stored = await store.head_to_head(
        team_a_id,
        team_b_id,
        before=before,
        limit=limit,
    )
    if stored:
        return stored

    fetched = tuple(
        match
        for match in await source.head_to_head(
            team_a_id=team_a_id,
            team_b_id=team_b_id,
            last=limit,
        )
        if match.kickoff < before
    )
    await store.upsert_many(fetched)
    return fetched
