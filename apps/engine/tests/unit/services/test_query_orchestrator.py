import asyncio
import json

import pytest

from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiReply,
    GeminiRequest,
    ThoughtCallback,
)
from bet_researcher.services.query_orchestrator import (
    QueryOrchestrationError,
    orchestrate_research_query,
)

pytestmark = pytest.mark.unit


class FakeGemini:
    def __init__(self, *replies: GeminiReply | GeminiError) -> None:
        self._replies = list(replies)
        self.requests: list[GeminiRequest] = []

    async def generate(
        self,
        request: GeminiRequest,
        on_thought: ThoughtCallback | None = None,
    ) -> GeminiReply:
        del on_thought
        self.requests.append(request)
        reply = self._replies.pop(0)
        if isinstance(reply, GeminiError):
            raise reply
        return reply


def _reply(**body: object) -> GeminiReply:
    return GeminiReply(text=json.dumps(body), model_version="gemini-test")


def test_query_is_translated_into_validated_match_research_inputs() -> None:
    gateway = FakeGemini(
        _reply(
            request_type="match_forecast",
            interpretation="Research Arsenal v Chelsea and price over 2.5 goals.",
            matches=[
                {
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "kickoff": None,
                    "predictions": [{"text": "Over 2.5 total goals", "offered_odds": 1.91}],
                }
            ],
            clarification_questions=[],
        )
    )

    plan = asyncio.run(
        orchestrate_research_query(
            gateway,
            "Can you research Arsenal against Chelsea and check over 2.5 at 1.91?",
        )
    )

    assert plan.ready
    assert not plan.ready_for_open_research
    assert plan.research_question is None
    assert plan.interpretation.startswith("Research Arsenal")
    assert plan.model_version == "gemini-test"
    assert len(plan.matches) == 1
    match = plan.matches[0]
    assert match.client_match_id.startswith("query-")
    assert match.home_team == "Arsenal"
    assert match.away_team == "Chelsea"
    assert match.kickoff is None
    assert match.selections[0].prediction == "Over 2.5 total goals"
    assert match.selections[0].offered_odds == 1.91
    (request,) = gateway.requests
    assert request.response_schema is not None
    assert "Can you research Arsenal" in request.prompt
    assert request.search is None


def test_ambiguous_query_returns_questions_without_partial_matches() -> None:
    gateway = FakeGemini(
        _reply(
            request_type="match_forecast",
            interpretation="The opponent is missing.",
            matches=[],
            research_question=None,
            clarification_questions=["Which team is Liverpool playing?"],
        )
    )

    plan = asyncio.run(orchestrate_research_query(gateway, "Will Liverpool win?"))

    assert not plan.ready
    assert plan.matches == ()
    assert plan.clarification_questions == ("Which team is Liverpool playing?",)


def test_historical_explanation_routes_to_open_research() -> None:
    gateway = FakeGemini(
        _reply(
            request_type="open_research",
            interpretation="Explain Paderborn's eight-goal performance.",
            matches=[],
            research_question="How did Paderborn score eight goals?",
            clarification_questions=[],
        )
    )

    plan = asyncio.run(
        orchestrate_research_query(
            gateway,
            "How exactly did Paderborn score 8 goals? Make that make sense to me.",
        )
    )

    assert not plan.ready
    assert plan.ready_for_open_research
    assert plan.matches == ()
    assert plan.research_question == "How did Paderborn score eight goals?"


def test_query_with_invalid_model_output_fails_closed() -> None:
    gateway = FakeGemini(GeminiReply(text="not-json"))

    with pytest.raises(QueryOrchestrationError, match="could not be interpreted safely"):
        asyncio.run(orchestrate_research_query(gateway, "Research Arsenal v Chelsea"))


def test_unavailable_gateway_has_a_clear_error() -> None:
    with pytest.raises(QueryOrchestrationError, match="not available"):
        asyncio.run(orchestrate_research_query(None, "Research Arsenal v Chelsea"))


def test_gateway_failure_is_not_exposed_as_provider_detail() -> None:
    gateway = FakeGemini(GeminiError("secret provider detail"))

    with pytest.raises(QueryOrchestrationError, match="could not be interpreted right now"):
        asyncio.run(orchestrate_research_query(gateway, "Research Arsenal v Chelsea"))
