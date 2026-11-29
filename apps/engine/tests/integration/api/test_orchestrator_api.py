import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from bet_researcher.api.app import create_app
from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.integrations.gemini_types import (
    GeminiReply,
    GeminiRequest,
    GroundingSource,
    ThoughtCallback,
)
from bet_researcher.services.research_models import GoalsAnalysis, MatchResearchInput


class QueryGateway:
    def __init__(self, *replies: GeminiReply) -> None:
        self._replies = list(replies)

    async def generate(
        self,
        request: GeminiRequest,
        on_thought: ThoughtCallback | None = None,
    ) -> GeminiReply:
        del request, on_thought
        return self._replies.pop(0)


class QueryPipeline:
    async def analyze(self, match: MatchResearchInput, progress: object) -> GoalsAnalysis:
        del progress
        return GoalsAnalysis(
            baseline=ExpectedGoals(home=1.4, away=1.0),
            final=ExpectedGoals(home=1.4, away=1.0),
            confidence="medium",
            home_summary="Home summary.",
            away_summary="Away summary.",
            model_version="pipeline-test",
            resolved_fixture_id=321,
            resolved_home_team=match.home_team,
            resolved_away_team=match.away_team,
            resolved_kickoff=datetime.now(UTC) + timedelta(days=1),
            resolved_selections=match.selections,
        )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_natural_language_query_submits_research_jobs() -> None:
    gateway = QueryGateway(
        GeminiReply(
            text=json.dumps(
                {
                    "request_type": "match_forecast",
                    "interpretation": "Research Arsenal v Chelsea.",
                    "matches": [
                        {
                            "home_team": "Arsenal",
                            "away_team": "Chelsea",
                            "kickoff": None,
                            "predictions": [{"text": "Over 2.5 goals", "offered_odds": 1.9}],
                        }
                    ],
                    "clarification_questions": [],
                }
            ),
            model_version="query-test",
        )
    )
    app = create_app(pipeline=QueryPipeline(), orchestrator_gateway=gateway)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.post(
            "/v1/research/query",
            json={"question": "Research Arsenal v Chelsea and check over 2.5 at 1.90"},
            headers={"X-Research-Session": "query-session-123"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "submitted"
        assert body["matches"][0]["home_team"] == "Arsenal"
        assert body["jobs"][0]["status"] in {"queued", "running", "complete"}

        for _ in range(30):
            job = await client.get(
                f"/v1/research/jobs/{body['jobs'][0]['job_id']}",
                headers={"X-Research-Session": "query-session-123"},
            )
            if job.json()["status"] == "complete":
                break
            await asyncio.sleep(0.01)
        assert job.json()["status"] == "complete"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_ambiguous_query_returns_clarification_without_starting_jobs() -> None:
    gateway = QueryGateway(
        GeminiReply(
            text=json.dumps(
                {
                    "request_type": "match_forecast",
                    "interpretation": "The opponent is missing.",
                    "matches": [],
                    "research_question": None,
                    "clarification_questions": ["Which team is Liverpool playing?"],
                }
            ),
            model_version="query-test",
        )
    )
    app = create_app(pipeline=QueryPipeline(), orchestrator_gateway=gateway)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.post(
            "/v1/research/query",
            json={"question": "Will Liverpool win?"},
            headers={"X-Research-Session": "query-session-123"},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "needs_clarification"
    assert response.json()["jobs"] == []
    assert response.json()["clarification_questions"] == ["Which team is Liverpool playing?"]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_historical_question_returns_grounded_answer() -> None:
    gateway = QueryGateway(
        GeminiReply(
            text=json.dumps(
                {
                    "request_type": "open_research",
                    "interpretation": "Explain Paderborn's eight-goal performance.",
                    "matches": [],
                    "research_question": "How did Paderborn score eight goals?",
                    "clarification_questions": [],
                }
            ),
            model_version="query-test",
        ),
        GeminiReply(
            text="Paderborn created repeated high-quality chances and finished efficiently.",
            sources=(
                GroundingSource(
                    uri="https://example.com/report",
                    title="Official match report",
                    domain="example.com",
                ),
            ),
            search_queries=("Paderborn eight goals match report",),
            model_version="research-test",
        ),
    )
    app = create_app(pipeline=QueryPipeline(), orchestrator_gateway=gateway)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.post(
            "/v1/research/query",
            json={"question": "How exactly did Paderborn score 8 goals?"},
            headers={"X-Research-Session": "query-session-123"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert body["jobs"] == []
    assert body["answer"]["answer"].startswith("Paderborn")
    assert body["answer"]["sources"][0]["title"] == "Official match report"
