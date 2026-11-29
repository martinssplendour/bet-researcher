"""FastAPI application factory with an injectable Phase 2 analysis boundary."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from bet_researcher.api.orchestrator_routes import router as orchestrator_router
from bet_researcher.api.research_routes import router as research_router
from bet_researcher.api.ticket_routes import router as ticket_router
from bet_researcher.integrations.gemini_types import GeminiGateway
from bet_researcher.services.research_job_coordinator import (
    ResearchJobCoordinator,
    UnavailableGoalsPipeline,
)
from bet_researcher.services.research_models import GoalsAnalysisPipeline
from bet_researcher.services.runtime import production_runtime

DEFAULT_WEB_ORIGINS = ("http://localhost:3000", "http://127.0.0.1:3000")


def create_app(
    *,
    pipeline: GoalsAnalysisPipeline | None = None,
    ticket_gateway: GeminiGateway | None = None,
    orchestrator_gateway: GeminiGateway | None = None,
    production: bool = False,
    web_origins: Sequence[str] = DEFAULT_WEB_ORIGINS,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if production and pipeline is None:
            async with production_runtime() as runtime:
                coordinator = ResearchJobCoordinator(runtime.goals_pipeline)
                app.state.research_coordinator = coordinator
                app.state.ticket_gateway = runtime.gemini
                app.state.orchestrator_gateway = runtime.gemini
                await coordinator.start()
                try:
                    yield
                finally:
                    await coordinator.close()
            return
        coordinator = ResearchJobCoordinator(pipeline or UnavailableGoalsPipeline())
        app.state.research_coordinator = coordinator
        app.state.ticket_gateway = ticket_gateway
        app.state.orchestrator_gateway = orchestrator_gateway or ticket_gateway
        await coordinator.start()
        try:
            yield
        finally:
            await coordinator.close()

    app = FastAPI(
        title="Bet Researcher Engine",
        version="0.1.0",
        description="Goals-first football research. User reports are never persisted.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(web_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "X-Research-Session"],
    )
    app.include_router(research_router)
    app.include_router(orchestrator_router)
    app.include_router(ticket_router)

    @app.get("/health", tags=["operations"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app(production=True)
