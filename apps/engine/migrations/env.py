"""Alembic environment for the async PostgreSQL engine."""

import asyncio
import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import dotenv_values
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from bet_researcher.repositories.api_football_cache_row import ApiFootballCacheRow
from bet_researcher.repositories.database import Base
from bet_researcher.repositories.historical_fixture_row import HistoricalFixtureRow

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

_ = (ApiFootballCacheRow, HistoricalFixtureRow)
target_metadata = Base.metadata
VERSION_TABLE = "bet_researcher_alembic_version"
REPOSITORY_ENV = Path(__file__).resolve().parents[3] / ".env"


def _database_url() -> str:
    configured = os.getenv("DATABASE_URL") or dotenv_values(REPOSITORY_ENV).get("DATABASE_URL")
    url = configured.strip() if isinstance(configured, str) else ""
    if not url:
        raise RuntimeError("DATABASE_URL is required to run migrations.")
    return url


def run_migrations_offline() -> None:
    """Generate SQL without opening a database connection."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        version_table=VERSION_TABLE,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: object) -> None:
    """Configure Alembic on a synchronous connection proxy."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        version_table=VERSION_TABLE,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations through SQLAlchemy's async engine."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _database_url()
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations against the configured PostgreSQL database."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
