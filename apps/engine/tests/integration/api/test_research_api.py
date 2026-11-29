"""HTTP contract for temporary browser-session research jobs."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from bet_researcher.api.app import create_app
from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.services.research_models import (
    GoalsAnalysis,
    MatchResearchInput,
    PredictionAssessment,
)


class ImmediatePipeline:
    async def analyze(self, match: MatchResearchInput, progress: object) -> GoalsAnalysis:
        progress_callback = progress
        await progress_callback("evidence", 45, "Historical evidence loaded.")  # type: ignore[operator]
        return GoalsAnalysis(
            baseline=ExpectedGoals(home=1.7, away=1.1),
            final=ExpectedGoals(home=1.8, away=1.0),
            confidence="high",
            home_summary="The home side has the stronger attack.",
            away_summary="The away side remains a scoring threat.",
            analysis_summary="Arsenal have carried the stronger scoring threat recently.",
            prediction_assessments=tuple(
                PredictionAssessment(
                    prediction=selection.prediction,
                    verdict="looks_likely",
                    confidence="medium",
                    explanation="Recent scoring supports this possibility.",
                )
                for selection in match.selections
            ),
            resolved_selections=match.selections,
            first_half_expected_goals=ExpectedGoals(home=0.8, away=0.45),
            second_half_expected_goals=ExpectedGoals(home=1.0, away=0.55),
            model_version="integration-v1",
            resolved_fixture_id=match.fixture_id or 999,
            resolved_home_team=match.home_team,
            resolved_away_team=match.away_team,
            resolved_kickoff=match.kickoff or datetime.now(UTC) + timedelta(days=1),
        )


def payload() -> dict[str, object]:
    return {
        "matches": [
            {
                "client_match_id": "match-1",
                "fixture_id": 123,
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "kickoff": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                "selections": [
                    {
                        "prediction": "First half over 0.5 goals",
                        "market": "total_over",
                        "period": "first_half",
                        "line": 0.5,
                        "offered_odds": 1.95,
                    }
                ],
            }
        ]
    }


@pytest.mark.integration
@pytest.mark.asyncio
async def test_create_poll_and_delete_research_job() -> None:
    app = create_app(pipeline=ImmediatePipeline())
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.post(
            "/v1/research/jobs",
            json=payload(),
            headers={"X-Research-Session": "session-12345678"},
        )
        assert response.status_code == 202
        job_id = response.json()["jobs"][0]["job_id"]

        for _ in range(30):
            polled = await client.get(
                f"/v1/research/jobs/{job_id}",
                headers={"X-Research-Session": "session-12345678"},
            )
            if polled.json()["status"] == "complete":
                break
            await asyncio.sleep(0.01)

        body = polled.json()
        assert body["status"] == "complete"
        assert body["report"]["expected_goals"] == {"home": 1.8, "away": 1.0}
        assert body["report"]["analysis_summary"].startswith("Arsenal")
        assert body["report"]["selections"][0]["verdict"] == "strong"
        assert body["report"]["selections"][0]["period"] == "first_half"
        assert body["report"]["selections"][0]["fair_odds"] > 1.0

        deleted = await client.delete(
            f"/v1/research/jobs/{job_id}",
            headers={"X-Research-Session": "session-12345678"},
        )
        assert deleted.status_code == 204


@pytest.mark.integration
@pytest.mark.asyncio
async def test_job_cannot_be_read_from_another_session() -> None:
    app = create_app(pipeline=ImmediatePipeline())
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        created = await client.post(
            "/v1/research/jobs",
            json=payload(),
            headers={"X-Research-Session": "session-12345678"},
        )
        job_id = created.json()["jobs"][0]["job_id"]

        response = await client.get(
            f"/v1/research/jobs/{job_id}",
            headers={"X-Research-Session": "other-session-1234"},
        )

        assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
async def test_research_job_accepts_an_omitted_kickoff() -> None:
    app = create_app(pipeline=ImmediatePipeline())
    request_payload = payload()
    del request_payload["matches"][0]["kickoff"]  # type: ignore[index]
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.post(
            "/v1/research/jobs",
            json=request_payload,
            headers={"X-Research-Session": "session-12345678"},
        )

        assert response.status_code == 202
        assert response.json()["jobs"][0]["kickoff"] is None


@pytest.mark.integration
@pytest.mark.asyncio
async def test_research_job_accepts_no_predictions_and_returns_facts() -> None:
    app = create_app(pipeline=ImmediatePipeline())
    request_payload = payload()
    del request_payload["matches"][0]["selections"]  # type: ignore[index]
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.post(
            "/v1/research/jobs",
            json=request_payload,
            headers={"X-Research-Session": "session-no-predictions"},
        )
        assert response.status_code == 202
        job_id = response.json()["jobs"][0]["job_id"]

        for _ in range(30):
            polled = await client.get(
                f"/v1/research/jobs/{job_id}",
                headers={"X-Research-Session": "session-no-predictions"},
            )
            if polled.json()["status"] == "complete":
                break
            await asyncio.sleep(0.01)

        report = polled.json()["report"]
        assert report["selections"] == []
        assert report["joint_probability"] is None
        assert report["joint_fair_odds"] is None
        assert report["expected_goals"] == {"home": 1.8, "away": 1.0}
        assert report["top_scorelines"]
        assert report["analysis_summary"]
