"""Natural-language entry point for planning and executing football research."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, status

from bet_researcher.api.orchestrator_schemas import (
    ResearchQuestionRequest,
    ResearchQuestionResponse,
)
from bet_researcher.api.research_routes import SessionHeader
from bet_researcher.api.schemas import ResearchJobResponse
from bet_researcher.integrations.gemini_types import GeminiGateway
from bet_researcher.services.open_question_researcher import (
    OpenQuestionResearchError,
    research_open_question,
)
from bet_researcher.services.query_orchestrator import (
    QueryOrchestrationError,
    QueryOrchestratorUnavailableError,
    orchestrate_research_query,
)
from bet_researcher.services.research_job_coordinator import ResearchJobCoordinator

router = APIRouter(prefix="/v1/research", tags=["research"])


@router.post("/query", response_model=ResearchQuestionResponse)
async def submit_research_question(
    payload: ResearchQuestionRequest,
    request: Request,
    session_id: SessionHeader,
) -> ResearchQuestionResponse:
    gateway: GeminiGateway | None = getattr(request.app.state, "orchestrator_gateway", None)
    try:
        plan = await orchestrate_research_query(gateway, payload.question)
    except QueryOrchestratorUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except QueryOrchestrationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    if not plan.ready:
        if plan.ready_for_open_research and plan.research_question is not None:
            if gateway is None:  # pragma: no cover - orchestration already guards this
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Natural-language research is not available right now.",
                )
            try:
                answer = await research_open_question(
                    gateway,
                    plan.research_question,
                    as_of=datetime.now(UTC),
                )
            except OpenQuestionResearchError as error:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=str(error),
                ) from error
            return ResearchQuestionResponse.from_plan(plan, answer=answer)
        return ResearchQuestionResponse.from_plan(plan)

    coordinator: ResearchJobCoordinator = request.app.state.research_coordinator
    for job_id in payload.replace_job_ids:
        await coordinator.delete(session_id, job_id)
    snapshots = await coordinator.submit_many(session_id, plan.matches)
    jobs = tuple(ResearchJobResponse.model_validate(snapshot) for snapshot in snapshots)
    return ResearchQuestionResponse.from_plan(plan, jobs)
