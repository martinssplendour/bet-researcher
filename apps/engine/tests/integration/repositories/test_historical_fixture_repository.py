import asyncio
import os
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.repositories.database import Base
from bet_researcher.repositories.historical_fixture_repository import (
    HistoricalFixtureRepository,
)

pytestmark = pytest.mark.integration


def _match(fixture_id: int, *, home_goals: int = 2) -> MatchRecord:
    return MatchRecord(
        fixture_id=fixture_id,
        kickoff=datetime(2026, 11, fixture_id % 20 + 1, 20, 0, tzinfo=UTC),
        season=2026,
        competition_id=39,
        home_team_id=42,
        away_team_id=49,
        home_goals=home_goals,
        away_goals=1,
    )


def test_upserts_and_reads_historical_fixtures() -> None:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL repository tests.")

    async def exercise() -> None:
        engine = create_async_engine(database_url)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.drop_all)
                await connection.run_sync(Base.metadata.create_all)

            sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with sessions.begin() as session:
                repository = HistoricalFixtureRepository(session)
                assert await repository.upsert_many((_match(101), _match(102))) == 2

            async with sessions.begin() as session:
                repository = HistoricalFixtureRepository(session)
                assert await repository.upsert_many((_match(101, home_goals=4),)) == 1
                matches = await repository.for_team(42)

            assert [match.fixture_id for match in matches] == [101, 102]
            assert matches[0].home_goals == 4
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.drop_all)
            await engine.dispose()

    asyncio.run(exercise())
