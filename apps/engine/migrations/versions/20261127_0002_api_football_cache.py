"""Create the persistent API-Football response cache.

Revision ID: 20261127_0002
Revises: 20261126_0001
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0002"
down_revision: str | None = "20261126_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bet_researcher_api_cache",
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("endpoint", sa.String(length=80), nullable=False),
        sa.Column("parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cache_key", name="pk_bet_researcher_api_cache"),
    )
    op.create_index(
        "ix_bet_researcher_api_cache_expires_at",
        "bet_researcher_api_cache",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_bet_researcher_api_cache_expires_at",
        table_name="bet_researcher_api_cache",
    )
    op.drop_table("bet_researcher_api_cache")
