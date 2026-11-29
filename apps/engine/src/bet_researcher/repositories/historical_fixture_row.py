"""Database representation of an immutable completed football fixture."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.repositories.database import Base


class HistoricalFixtureRow(Base):
    """A completed result retained as reusable model evidence, never user research."""

    __tablename__ = "bet_researcher_historical_fixtures"
    __table_args__ = (
        CheckConstraint("home_team_id <> away_team_id", name="different_teams"),
        CheckConstraint("home_goals >= 0", name="home_goals_non_negative"),
        CheckConstraint("away_goals >= 0", name="away_goals_non_negative"),
        Index("ix_bet_researcher_fixtures_home_kickoff", "home_team_id", "kickoff"),
        Index("ix_bet_researcher_fixtures_away_kickoff", "away_team_id", "kickoff"),
        Index(
            "ix_bet_researcher_fixtures_competition_season_kickoff",
            "competition_id",
            "season",
            "kickoff",
        ),
    )

    fixture_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    kickoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    season: Mapped[int] = mapped_column(Integer, nullable=False)
    competition_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    home_team_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    away_team_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    home_goals: Mapped[int] = mapped_column(Integer, nullable=False)
    away_goals: Mapped[int] = mapped_column(Integer, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    @classmethod
    def from_domain(cls, match: MatchRecord) -> "HistoricalFixtureRow":
        """Build a row without leaking ORM types into the domain model."""
        return cls(**cls.values_from_domain(match))

    @staticmethod
    def values_from_domain(match: MatchRecord) -> dict[str, Any]:
        """Column values used by both ORM construction and PostgreSQL upsert."""
        return {
            "fixture_id": match.fixture_id,
            "kickoff": match.kickoff,
            "season": match.season,
            "competition_id": match.competition_id,
            "home_team_id": match.home_team_id,
            "away_team_id": match.away_team_id,
            "home_goals": match.home_goals,
            "away_goals": match.away_goals,
        }

    def to_domain(self) -> MatchRecord:
        """Return the pure immutable model consumed by the calculation engine."""
        return MatchRecord(
            fixture_id=self.fixture_id,
            kickoff=self.kickoff,
            season=self.season,
            competition_id=self.competition_id,
            home_team_id=self.home_team_id,
            away_team_id=self.away_team_id,
            home_goals=self.home_goals,
            away_goals=self.away_goals,
        )
