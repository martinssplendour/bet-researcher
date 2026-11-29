import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.services.historical_fixture_importer import import_historical_fixtures
from bet_researcher.services.historical_match_loader import HistoricalMatchRequest

pytestmark = pytest.mark.unit


def _match(fixture_id: int) -> MatchRecord:
    return MatchRecord(
        fixture_id=fixture_id,
        kickoff=datetime(2026, 11, fixture_id % 20 + 1, tzinfo=UTC),
        season=2026,
        competition_id=39,
        home_team_id=42,
        away_team_id=49,
        home_goals=2,
        away_goals=1,
    )


@dataclass
class FakeSource:
    async def completed_matches(
        self,
        *,
        season: int,
        team_id: int | None = None,
        league_id: int | None = None,
    ) -> tuple[MatchRecord, ...]:
        return (_match(season),)


@dataclass
class RecordingWriter:
    saved: tuple[MatchRecord, ...] = field(default_factory=tuple)

    async def upsert_many(self, matches: Sequence[MatchRecord]) -> int:
        self.saved = tuple(matches)
        return len(matches)


def test_imports_deduplicated_history_into_the_writer() -> None:
    writer = RecordingWriter()
    request = HistoricalMatchRequest(42, 49, 39, 2026, 2025)

    summary = asyncio.run(import_historical_fixtures(FakeSource(), writer, request))

    assert [match.fixture_id for match in writer.saved] == [2025, 2026]
    assert summary.fixtures_loaded == 2
    assert summary.fixtures_saved == 2
