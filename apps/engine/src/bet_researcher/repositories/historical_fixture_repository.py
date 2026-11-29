"""Read and upsert completed fixtures in PostgreSQL."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.repositories.database import SessionFactory, transactional_session
from bet_researcher.repositories.historical_fixture_row import HistoricalFixtureRow


class HistoricalFixtureRepository:
    """Persistence boundary for reusable completed-match facts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_many(self, matches: Sequence[MatchRecord]) -> int:
        """Insert new results and correct existing ones without creating duplicates."""
        if not matches:
            return 0
        values = [HistoricalFixtureRow.values_from_domain(match) for match in matches]
        statement = insert(HistoricalFixtureRow).values(values)
        excluded = statement.excluded
        statement = statement.on_conflict_do_update(
            index_elements=[HistoricalFixtureRow.fixture_id],
            set_={
                "kickoff": excluded.kickoff,
                "season": excluded.season,
                "competition_id": excluded.competition_id,
                "home_team_id": excluded.home_team_id,
                "away_team_id": excluded.away_team_id,
                "home_goals": excluded.home_goals,
                "away_goals": excluded.away_goals,
                "imported_at": datetime.now(UTC),
            },
        )
        await self._session.execute(statement)
        return len(matches)

    async def for_team(
        self,
        team_id: int,
        *,
        before: datetime | None = None,
    ) -> tuple[MatchRecord, ...]:
        """Read a team's completed history chronologically across competitions."""
        if team_id <= 0:
            raise ValueError("team_id must be positive.")
        statement = select(HistoricalFixtureRow).where(
            or_(
                HistoricalFixtureRow.home_team_id == team_id,
                HistoricalFixtureRow.away_team_id == team_id,
            )
        )
        if before is not None:
            statement = statement.where(HistoricalFixtureRow.kickoff < before)
        statement = statement.order_by(
            HistoricalFixtureRow.kickoff, HistoricalFixtureRow.fixture_id
        )
        rows = await self._session.scalars(statement)
        return tuple(row.to_domain() for row in rows)

    async def for_league(
        self,
        competition_id: int,
        season: int,
        *,
        before: datetime | None = None,
    ) -> tuple[MatchRecord, ...]:
        """Read one competition season without another provider request."""
        if competition_id <= 0 or season <= 0:
            raise ValueError("competition_id and season must be positive.")
        statement = select(HistoricalFixtureRow).where(
            HistoricalFixtureRow.competition_id == competition_id,
            HistoricalFixtureRow.season == season,
        )
        if before is not None:
            statement = statement.where(HistoricalFixtureRow.kickoff < before)
        statement = statement.order_by(
            HistoricalFixtureRow.kickoff, HistoricalFixtureRow.fixture_id
        )
        rows = await self._session.scalars(statement)
        return tuple(row.to_domain() for row in rows)

    async def head_to_head(
        self,
        team_a_id: int,
        team_b_id: int,
        *,
        before: datetime | None = None,
        limit: int = 10,
    ) -> tuple[MatchRecord, ...]:
        """Read recent meetings locally, spending no API-Football requests."""
        if team_a_id <= 0 or team_b_id <= 0 or team_a_id == team_b_id:
            raise ValueError("head-to-head requires two different positive team ids.")
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100.")
        statement = select(HistoricalFixtureRow).where(
            or_(
                and_(
                    HistoricalFixtureRow.home_team_id == team_a_id,
                    HistoricalFixtureRow.away_team_id == team_b_id,
                ),
                and_(
                    HistoricalFixtureRow.home_team_id == team_b_id,
                    HistoricalFixtureRow.away_team_id == team_a_id,
                ),
            )
        )
        if before is not None:
            statement = statement.where(HistoricalFixtureRow.kickoff < before)
        statement = statement.order_by(
            HistoricalFixtureRow.kickoff.desc(),
            HistoricalFixtureRow.fixture_id.desc(),
        ).limit(limit)
        rows = tuple(await self._session.scalars(statement))
        return tuple(row.to_domain() for row in reversed(rows))


class DatabaseHistoricalFixtureStore:
    """Open an independent transaction for each process-wide history operation."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def upsert_many(self, matches: Sequence[MatchRecord]) -> int:
        async with transactional_session(self._sessions) as session:
            return await HistoricalFixtureRepository(session).upsert_many(matches)

    async def for_team(
        self, team_id: int, *, before: datetime | None = None
    ) -> tuple[MatchRecord, ...]:
        async with transactional_session(self._sessions) as session:
            return await HistoricalFixtureRepository(session).for_team(team_id, before=before)

    async def for_league(
        self, competition_id: int, season: int, *, before: datetime | None = None
    ) -> tuple[MatchRecord, ...]:
        async with transactional_session(self._sessions) as session:
            return await HistoricalFixtureRepository(session).for_league(
                competition_id, season, before=before
            )

    async def head_to_head(
        self,
        team_a_id: int,
        team_b_id: int,
        *,
        before: datetime | None = None,
        limit: int = 10,
    ) -> tuple[MatchRecord, ...]:
        async with transactional_session(self._sessions) as session:
            return await HistoricalFixtureRepository(session).head_to_head(
                team_a_id, team_b_id, before=before, limit=limit
            )
