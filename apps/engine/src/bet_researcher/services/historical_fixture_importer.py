"""Import API-Football match history into the reusable PostgreSQL fact store."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.services.historical_match_loader import (
    CompletedMatchSource,
    HistoricalMatchRequest,
    load_historical_matches,
)


class HistoricalFixtureWriter(Protocol):
    """Storage behaviour required by the importer."""

    async def upsert_many(self, matches: Sequence[MatchRecord]) -> int: ...


@dataclass(frozen=True, slots=True)
class HistoricalImportSummary:
    fixtures_loaded: int
    fixtures_saved: int


async def import_historical_fixtures(
    source: CompletedMatchSource,
    writer: HistoricalFixtureWriter,
    request: HistoricalMatchRequest,
) -> HistoricalImportSummary:
    """Load, deduplicate and save the two-season evidence for one future match."""
    matches = await load_historical_matches(source, request)
    saved = await writer.upsert_many(matches)
    return HistoricalImportSummary(fixtures_loaded=len(matches), fixtures_saved=saved)
