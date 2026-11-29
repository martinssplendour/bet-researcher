"""Production resource lifetime for the connected three-phase pipeline."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from bet_researcher.core.settings import Settings, load_settings
from bet_researcher.integrations.api_football_client import ApiFootballClient
from bet_researcher.integrations.gemini_client import build_gemini_client
from bet_researcher.integrations.gemini_types import GeminiGateway
from bet_researcher.repositories.api_football_cache_repository import (
    DatabaseApiFootballCache,
)
from bet_researcher.repositories.database import create_database_engine, create_session_factory
from bet_researcher.repositories.historical_fixture_repository import (
    DatabaseHistoricalFixtureStore,
)
from bet_researcher.services.api_football_fact_sheet_source import ApiFootballFactSheetSource
from bet_researcher.services.gemini_team_resolver import GeminiTeamPairResolver
from bet_researcher.services.integrated_goals_pipeline import IntegratedGoalsAnalysisPipeline
from bet_researcher.services.team_alias_cache import PostgresTeamAliasCache


@dataclass(frozen=True, slots=True)
class ProductionRuntime:
    """Shared production services backed by one set of provider clients."""

    goals_pipeline: IntegratedGoalsAnalysisPipeline
    gemini: GeminiGateway


@asynccontextmanager
async def production_runtime(
    settings: Settings | None = None,
) -> AsyncIterator[ProductionRuntime]:
    """Create shared provider, database and Gemini clients, then close all of them."""
    configuration = settings or load_settings()
    engine = create_database_engine(
        configuration.database_url,
        echo=configuration.app_env == "development" and configuration.log_level == "DEBUG",
    )
    sessions = create_session_factory(engine)
    cache = DatabaseApiFootballCache(sessions)
    history = DatabaseHistoricalFixtureStore(sessions)
    football = ApiFootballClient(
        api_key=configuration.api_football_key,
        base_url=configuration.api_football_base_url,
        cache=cache,
    )
    gemini = build_gemini_client(configuration)
    source = ApiFootballFactSheetSource(
        football,
        history,
        team_resolver=GeminiTeamPairResolver(gemini),
        alias_cache=PostgresTeamAliasCache(cache),
    )
    try:
        yield ProductionRuntime(
            goals_pipeline=IntegratedGoalsAnalysisPipeline(source, gemini),
            gemini=gemini,
        )
    finally:
        await football.close()
        await gemini.close()
        await engine.dispose()


@asynccontextmanager
async def production_goals_pipeline(
    settings: Settings | None = None,
) -> AsyncIterator[IntegratedGoalsAnalysisPipeline]:
    """Backward-compatible context for callers that only need match analysis."""
    async with production_runtime(settings) as runtime:
        yield runtime.goals_pipeline
