"""SQLAlchemy base, engine and session construction for PostgreSQL."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base shared by all persistent football-fact tables."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


type SessionFactory = async_sessionmaker[AsyncSession]

DATABASE_POOL_SIZE = 3
DATABASE_POOL_TIMEOUT_SECONDS = 30
DATABASE_POOL_RECYCLE_SECONDS = 300


def create_database_engine(database_url: str, *, echo: bool = False) -> AsyncEngine:
    """Create a small async pool that stays below Supabase session-pooler limits."""
    if not database_url.strip():
        raise ValueError("Database URL cannot be blank.")
    return create_async_engine(
        database_url,
        echo=echo,
        pool_pre_ping=True,
        pool_size=DATABASE_POOL_SIZE,
        max_overflow=0,
        pool_timeout=DATABASE_POOL_TIMEOUT_SECONDS,
        pool_recycle=DATABASE_POOL_RECYCLE_SECONDS,
    )


def create_session_factory(engine: AsyncEngine) -> SessionFactory:
    """Create independent sessions; sessions must never be shared across tasks."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@asynccontextmanager
async def transactional_session(factory: SessionFactory) -> AsyncIterator[AsyncSession]:
    """Commit one repository workflow or roll it back on failure."""
    async with factory.begin() as session:
        yield session
