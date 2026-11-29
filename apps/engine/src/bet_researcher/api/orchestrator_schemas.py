"""HTTP contracts for natural-language research planning and submission."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from bet_researcher.api.schemas import ResearchJobResponse
from bet_researcher.services.open_question_researcher import OpenResearchAnswer
from bet_researcher.services.query_orchestrator import (
    MAX_MATCHES,
    MAX_QUERY_CHARS,
    OrchestratedResearchPlan,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResearchQuestionRequest(_StrictModel):
    question: Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS)]
    replace_job_ids: Annotated[list[str], Field(default_factory=list, max_length=MAX_MATCHES)]


class PlannedSelectionResponse(BaseModel):
    prediction: str
    offered_odds: float | None


class PlannedMatchResponse(BaseModel):
    client_match_id: str
    home_team: str
    away_team: str
    kickoff: datetime | None
    selections: tuple[PlannedSelectionResponse, ...]


class OpenResearchSourceResponse(BaseModel):
    uri: str
    title: str
    domain: str | None


class OpenResearchAnswerResponse(BaseModel):
    answer: str
    sources: tuple[OpenResearchSourceResponse, ...]
    search_queries: tuple[str, ...]
    prompt_version: str
    model_version: str | None

    @classmethod
    def from_domain(cls, answer: OpenResearchAnswer) -> Self:
        return cls(
            answer=answer.answer,
            sources=tuple(
                OpenResearchSourceResponse(
                    uri=source.uri,
                    title=source.title,
                    domain=source.domain,
                )
                for source in answer.sources
            ),
            search_queries=answer.search_queries,
            prompt_version=answer.prompt_version,
            model_version=answer.model_version,
        )


class ResearchQuestionResponse(BaseModel):
    status: Literal["submitted", "answered", "needs_clarification"]
    interpretation: str
    clarification_questions: tuple[str, ...]
    matches: tuple[PlannedMatchResponse, ...]
    jobs: tuple[ResearchJobResponse, ...]
    answer: OpenResearchAnswerResponse | None
    prompt_version: str
    model_version: str | None

    @classmethod
    def from_plan(
        cls,
        plan: OrchestratedResearchPlan,
        jobs: tuple[ResearchJobResponse, ...] = (),
        answer: OpenResearchAnswer | None = None,
    ) -> Self:
        return cls(
            status=(
                "answered" if answer is not None else "submitted" if jobs else "needs_clarification"
            ),
            interpretation=plan.interpretation,
            clarification_questions=plan.clarification_questions,
            matches=tuple(
                PlannedMatchResponse(
                    client_match_id=match.client_match_id,
                    home_team=match.home_team,
                    away_team=match.away_team,
                    kickoff=match.kickoff,
                    selections=tuple(
                        PlannedSelectionResponse(
                            prediction=selection.prediction,
                            offered_odds=selection.offered_odds,
                        )
                        for selection in match.selections
                    ),
                )
                for match in plan.matches
            ),
            jobs=jobs,
            answer=(OpenResearchAnswerResponse.from_domain(answer) if answer is not None else None),
            prompt_version=plan.prompt_version,
            model_version=plan.model_version,
        )
