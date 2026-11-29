import asyncio
from datetime import UTC, datetime

import pytest

from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiReply,
    GeminiRequest,
    GroundingSource,
    ThoughtCallback,
)
from bet_researcher.services.open_question_researcher import (
    OpenQuestionResearchError,
    research_open_question,
)

pytestmark = pytest.mark.unit


class FakeGemini:
    def __init__(self, reply: GeminiReply | GeminiError) -> None:
        self.reply = reply
        self.requests: list[GeminiRequest] = []

    async def generate(
        self,
        request: GeminiRequest,
        on_thought: ThoughtCallback | None = None,
    ) -> GeminiReply:
        del on_thought
        self.requests.append(request)
        if isinstance(self.reply, GeminiError):
            raise self.reply
        return self.reply


def test_open_question_uses_search_and_returns_grounded_sources() -> None:
    gateway = FakeGemini(
        GeminiReply(
            text="Paderborn repeatedly created high-quality chances and finished efficiently.",
            sources=(
                GroundingSource(
                    uri="https://example.com/report",
                    title="Official match report",
                    domain="example.com",
                ),
            ),
            search_queries=("Paderborn 8 goals match report",),
            model_version="gemini-test",
        )
    )

    answer = asyncio.run(
        research_open_question(
            gateway,
            "How did Paderborn score eight goals?",
            as_of=datetime(2026, 11, 28, 20, 0, tzinfo=UTC),
        )
    )

    assert answer.answer.startswith("Paderborn")
    assert answer.sources[0].title == "Official match report"
    assert answer.search_queries == ("Paderborn 8 goals match report",)
    (request,) = gateway.requests
    assert request.search is not None
    assert request.response_schema is None
    assert "2026-11-28" in request.prompt


def test_open_question_provider_failure_has_safe_message() -> None:
    gateway = FakeGemini(GeminiError("provider detail"))

    with pytest.raises(OpenQuestionResearchError, match="unavailable right now"):
        asyncio.run(
            research_open_question(
                gateway,
                "How did Paderborn score eight goals?",
                as_of=datetime(2026, 11, 28, 20, 0, tzinfo=UTC),
            )
        )
