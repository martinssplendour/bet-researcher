"""Create the reusable historical fixtures table.

Revision ID: 20261126_0001
Revises: None
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261126_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bet_researcher_historical_fixtures",
        sa.Column("fixture_id", sa.BigInteger(), nullable=False),
        sa.Column("kickoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("competition_id", sa.BigInteger(), nullable=False),
        sa.Column("home_team_id", sa.BigInteger(), nullable=False),
        sa.Column("away_team_id", sa.BigInteger(), nullable=False),
        sa.Column("home_goals", sa.Integer(), nullable=False),
        sa.Column("away_goals", sa.Integer(), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "away_goals >= 0", name="ck_historical_fixtures_away_goals_non_negative"
        ),
        sa.CheckConstraint(
            "home_team_id <> away_team_id", name="ck_historical_fixtures_different_teams"
        ),
        sa.CheckConstraint(
            "home_goals >= 0", name="ck_historical_fixtures_home_goals_non_negative"
        ),
        sa.PrimaryKeyConstraint("fixture_id", name="pk_historical_fixtures"),
    )
    op.create_index(
        "ix_bet_researcher_fixtures_away_kickoff",
        "bet_researcher_historical_fixtures",
        ["away_team_id", "kickoff"],
    )
    op.create_index(
        "ix_bet_researcher_fixtures_competition_season_kickoff",
        "bet_researcher_historical_fixtures",
        ["competition_id", "season", "kickoff"],
    )
    op.create_index(
        "ix_bet_researcher_fixtures_home_kickoff",
        "bet_researcher_historical_fixtures",
        ["home_team_id", "kickoff"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_bet_researcher_fixtures_home_kickoff",
        table_name="bet_researcher_historical_fixtures",
    )
    op.drop_index(
        "ix_bet_researcher_fixtures_competition_season_kickoff",
        table_name="bet_researcher_historical_fixtures",
    )
    op.drop_index(
        "ix_bet_researcher_fixtures_away_kickoff",
        table_name="bet_researcher_historical_fixtures",
    )
    op.drop_table("bet_researcher_historical_fixtures")
