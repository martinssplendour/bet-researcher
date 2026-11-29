import asyncio
from datetime import UTC, datetime

import pytest

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.services.head_to_head_loader import load_head_to_head

pytestmark = pytest.mark.unit


def _match(fixture_id: int) -> MatchRecord:
    return MatchRecord(
        fixture_id=fixture_id,
        kickoff=datetime(2026, 1, fixture_id, tzinfo=UTC),
        season=2025,
        competition_id=39,
        home_team_id=42,
        away_team_id=49,
        home_goals=2,
        away_goals=1,
    )


class Store:
    def __init__(self, stored: tuple[MatchRecord, ...]) -> None:
        self.stored = stored
        self.saved: tuple[MatchRecord, ...] = ()

    async def head_to_head(
        self,
        team_a_id: int,
        team_b_id: int,
        *,
        before: datetime | None = None,
        limit: int = 10,
    ) -> tuple[MatchRecord, ...]:
        return self.stored

    async def upsert_many(self, matches: tuple[MatchRecord, ...]) -> int:
        self.saved = matches
        return len(matches)


class Source:
    def __init__(self, fetched: tuple[MatchRecord, ...]) -> None:
        self.fetched = fetched
        self.calls = 0

    async def head_to_head(
        self,
        *,
        team_a_id: int,
        team_b_id: int,
        last: int = 10,
    ) -> tuple[MatchRecord, ...]:
        self.calls += 1
        return self.fetched


def test_uses_stored_history_without_spending_api_quota() -> None:
    store = Store((_match(1),))
    source = Source((_match(2),))

    result = asyncio.run(
        load_head_to_head(
            store,
            source,
            team_a_id=42,
            team_b_id=49,
            before=datetime(2026, 12, 1, tzinfo=UTC),
        )
    )

    assert result == (_match(1),)
    assert source.calls == 0


def test_fetches_and_backfills_only_on_local_miss() -> None:
    store = Store(())
    source = Source((_match(1), _match(2)))

    result = asyncio.run(
        load_head_to_head(
            store,
            source,
            team_a_id=42,
            team_b_id=49,
            before=datetime(2026, 12, 1, tzinfo=UTC),
        )
    )

    assert result == (_match(1), _match(2))
    assert store.saved == result
    assert source.calls == 1
