"""Turn one natural-language question into validated research workflow inputs."""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError, model_validator

from bet_researcher.integrations.gemini_types import GeminiError, GeminiGateway, GeminiRequest
from bet_researcher.services.prompt_library import load_prompt
from bet_researcher.services.research_models import MatchResearchInput, ResearchSelection

PROMPT_VERSION = "query_orchestrator.v1"
MAX_QUERY_CHARS = 2_000
MAX_MATCHES = 12
MAX_PREDICTIONS_PER_MATCH = 6
MAX_CLARIFICATION_QUESTIONS = 3
LOGGER = logging.getLogger(__name__)
type ResearchRequestType = Literal["match_forecast", "open_research"]

# Gemini's serving compiler rejects the fully constrained Pydantic schema because nested array
# limits, string limits, numeric ranges and date-time formats produce too many states. The model
# receives this deliberately small structural schema; Pydantic and the domain constructors still
# enforce every real limit after generation.
PLANNER_RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "request_type": {
            "type": "string",
            "enum": ["match_forecast", "open_research"],
        },
        "interpretation": {"type": "string"},
        "matches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "home_team": {"type": "string"},
                    "away_team": {"type": "string"},
                    "kickoff": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                    },
                    "predictions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "offered_odds": {
                                    "anyOf": [{"type": "number"}, {"type": "null"}],
                                },
                            },
                            "required": ["text", "offered_odds"],
                        },
                    },
                },
                "required": ["home_team", "away_team", "kickoff", "predictions"],
            },
        },
        "research_question": {
            "anyOf": [{"type": "string"}, {"type": "null"}],
        },
        "clarification_questions": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "request_type",
        "interpretation",
        "matches",
        "research_question",
        "clarification_questions",
    ],
}


class QueryOrchestrationError(ValueError):
    """A natural-language request could not be turned into a safe research plan."""


class QueryOrchestratorUnavailableError(QueryOrchestrationError):
    """The model boundary required to plan a request is currently unavailable."""


class _PredictionOutput(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    offered_odds: float | None = Field(default=None, gt=1.0, le=1_000.0)


class _MatchOutput(BaseModel):
    home_team: str = Field(min_length=1, max_length=100)
    away_team: str = Field(min_length=1, max_length=100)
    kickoff: datetime | None = None
    predictions: list[_PredictionOutput] = Field(
        default_factory=list,
        max_length=MAX_PREDICTIONS_PER_MATCH,
    )

    @model_validator(mode="after")
    def valid_match(self) -> "_MatchOutput":
        if self.home_team.strip().casefold() == self.away_team.strip().casefold():
            raise ValueError("home_team and away_team must be different")
        if self.kickoff is not None and (
            self.kickoff.tzinfo is None or self.kickoff.utcoffset() is None
        ):
            raise ValueError("kickoff must include a timezone")
        return self


class _OrchestratorOutput(BaseModel):
    request_type: ResearchRequestType
    interpretation: str = Field(min_length=1, max_length=500)
    matches: list[_MatchOutput] = Field(default_factory=list, max_length=MAX_MATCHES)
    research_question: str | None = Field(default=None, min_length=1, max_length=MAX_QUERY_CHARS)
    clarification_questions: list[str] = Field(
        default_factory=list,
        max_length=MAX_CLARIFICATION_QUESTIONS,
    )

    @model_validator(mode="after")
    def complete_or_clarify(self) -> "_OrchestratorOutput":
        questions = [
            question.strip() for question in self.clarification_questions if question.strip()
        ]
        if questions:
            if self.matches or self.research_question is not None:
                raise ValueError("a plan cannot execute work while asking for clarification")
        elif self.request_type == "match_forecast":
            if not self.matches or self.research_question is not None:
                raise ValueError("a forecast plan needs matches only")
        elif not self.research_question or self.matches:
            raise ValueError("an open-research plan needs a research question only")
        self.clarification_questions = questions
        return self


@dataclass(frozen=True, slots=True)
class OrchestratedResearchPlan:
    """A safe plan ready for the coordinator, or concise questions for the user."""

    request_type: ResearchRequestType
    interpretation: str
    matches: tuple[MatchResearchInput, ...]
    research_question: str | None
    clarification_questions: tuple[str, ...]
    prompt_version: str
    model_version: str | None

    @property
    def ready(self) -> bool:
        return (
            self.request_type == "match_forecast"
            and bool(self.matches)
            and not self.clarification_questions
        )

    @property
    def ready_for_open_research(self) -> bool:
        return (
            self.request_type == "open_research"
            and self.research_question is not None
            and not self.clarification_questions
        )


async def orchestrate_research_query(
    gateway: GeminiGateway | None,
    question: str,
) -> OrchestratedResearchPlan:
    """Interpret a question; never fetch facts, calculate odds, or produce conclusions."""
    text = question.strip()
    if not text:
        raise QueryOrchestrationError("Write a football research question first.")
    if len(text) > MAX_QUERY_CHARS:
        raise QueryOrchestrationError(
            f"Keep the research question under {MAX_QUERY_CHARS:,} characters."
        )
    if gateway is None:
        raise QueryOrchestratorUnavailableError(
            "Natural-language research is not available right now."
        )

    prompt = load_prompt(PROMPT_VERSION)
    request = GeminiRequest(
        system_instruction=prompt.system_instruction,
        prompt=prompt.render(question=text),
        response_schema=PLANNER_RESPONSE_SCHEMA,
        thinking_level="low",
    )
    try:
        reply = await gateway.generate(request)
        output = _OrchestratorOutput.model_validate_json(reply.text)
    except GeminiError as error:
        LOGGER.warning("Research question orchestration failed: %s", error)
        raise QueryOrchestratorUnavailableError(
            "The research question could not be interpreted right now. Try again."
        ) from error
    except ValidationError as error:
        LOGGER.info("Research question produced an invalid plan: %s", error)
        raise QueryOrchestrationError(
            "The research question could not be interpreted safely. Add both teams and try again."
        ) from error

    matches = tuple(_to_match_input(match, index) for index, match in enumerate(output.matches, 1))
    return OrchestratedResearchPlan(
        request_type=output.request_type,
        interpretation=output.interpretation.strip(),
        matches=matches,
        research_question=(
            output.research_question.strip() if output.research_question is not None else None
        ),
        clarification_questions=tuple(output.clarification_questions),
        prompt_version=PROMPT_VERSION,
        model_version=reply.model_version,
    )


def _to_match_input(match: _MatchOutput, index: int) -> MatchResearchInput:
    return MatchResearchInput(
        client_match_id=f"query-{index}-{uuid4().hex}",
        fixture_id=None,
        home_team=match.home_team.strip(),
        away_team=match.away_team.strip(),
        kickoff=match.kickoff,
        selections=tuple(
            ResearchSelection(
                prediction=prediction.text.strip(),
                offered_odds=prediction.offered_odds,
            )
            for prediction in match.predictions
        ),
    )
