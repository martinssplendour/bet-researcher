"""HTTP contract for reading pasted and screenshot bet tickets."""

import base64
import json
from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from bet_researcher.api.app import create_app
from bet_researcher.integrations.gemini_types import GeminiReply, GeminiRequest, ThoughtCallback

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class FakeGateway:
    def __init__(self, reply: GeminiReply) -> None:
        self.reply = reply
        self.requests: list[GeminiRequest] = []

    async def generate(
        self,
        request: GeminiRequest,
        on_thought: ThoughtCallback | None = None,
    ) -> GeminiReply:
        del on_thought
        self.requests.append(request)
        return self.reply


def ticket_reply(*picks: Mapping[str, Any], total_odds: float | None = None) -> GeminiReply:
    return GeminiReply(
        text=json.dumps({"picks": list(picks), "total_odds": total_odds}),
        model_version="gemini-ticket-test",
    )


def readable_pick() -> dict[str, object]:
    return {
        "as_written": "Arsenal v Chelsea over 2.5 @ 1.90",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "competition": "Premier League",
        "kickoff_date": "2026-12-01",
        "market": "total_over",
        "line": 2.5,
        "odds": 1.9,
    }


async def post_ticket(payload: dict[str, object], gateway: FakeGateway | None) -> httpx.Response:
    app = create_app(ticket_gateway=gateway)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        return await client.post("/v1/tickets/read", json=payload)


async def test_text_ticket_keeps_standard_and_unusual_predictions_with_metadata() -> None:
    unusual = {
        **readable_pick(),
        "as_written": "Arsenal corners over 8.5",
        "market": "unsupported",
    }
    gateway = FakeGateway(ticket_reply(readable_pick(), unusual, total_odds=3.45))

    response = await post_ticket({"text": "Arsenal v Chelsea over 2.5"}, gateway)

    assert response.status_code == 200
    assert response.json() == {
        "picks": [
            {
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "prediction": "Arsenal v Chelsea over 2.5 @ 1.90",
                "market": "total_over",
                "period": "full_time",
                "line": 2.5,
                "score": None,
                "odds": 1.9,
                "as_written": "Arsenal v Chelsea over 2.5 @ 1.90",
                "competition": "Premier League",
                "kickoff_date": "2026-12-01",
            },
            {
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "prediction": "Arsenal corners over 8.5",
                "market": None,
                "period": None,
                "line": 2.5,
                "score": None,
                "odds": 1.9,
                "as_written": "Arsenal corners over 8.5",
                "competition": "Premier League",
                "kickoff_date": "2026-12-01",
            },
        ],
        "unclear": [],
        "total_odds": 3.45,
        "prompt_version": "ticket_reader.v3",
        "model_version": "gemini-ticket-test",
    }
    assert len(gateway.requests) == 1
    assert "Arsenal v Chelsea over 2.5" in gateway.requests[0].prompt


async def test_plain_matchup_loads_without_ai_as_a_facts_only_game() -> None:
    response = await post_ticket({"text": "real madrid vs alaves"}, None)

    assert response.status_code == 200
    body = response.json()
    assert body["picks"] == []
    assert body["unclear"] == [
        {
            "as_written": "real madrid vs alaves",
            "problem": "No prediction was added. Match research will still run.",
            "home_team": "real madrid",
            "away_team": "alaves",
        }
    ]
    assert body["total_odds"] is None
    assert body["model_version"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"image_base64": "not base64!", "mime_type": "image/png"},
        {
            "image_base64": base64.b64encode(b"GIF89a").decode(),
            "mime_type": "image/png",
        },
        {
            "image_base64": base64.b64encode(PNG).decode(),
            "mime_type": "image/jpeg",
        },
    ],
)
async def test_image_payload_is_strictly_validated(payload: dict[str, object]) -> None:
    gateway = FakeGateway(ticket_reply(readable_pick()))

    response = await post_ticket(payload, gateway)

    assert response.status_code == 422
    assert gateway.requests == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {
            "text": "Arsenal over 2.5",
            "image_base64": base64.b64encode(PNG).decode(),
            "mime_type": "image/png",
        },
        {"image_base64": base64.b64encode(PNG).decode()},
        {"text": "Arsenal over 2.5", "mime_type": "image/png"},
    ],
)
async def test_request_requires_exactly_one_complete_source(payload: dict[str, object]) -> None:
    gateway = FakeGateway(ticket_reply(readable_pick()))

    response = await post_ticket(payload, gateway)

    assert response.status_code == 422
    assert gateway.requests == []


async def test_unreadable_ticket_returns_an_actionable_422() -> None:
    response = await post_ticket({"text": "nothing readable"}, FakeGateway(ticket_reply()))

    assert response.status_code == 422
    assert "couldn't find any picks" in response.json()["detail"]


async def test_ticket_reader_returns_503_when_no_gateway_is_injected() -> None:
    response = await post_ticket({"text": "Arsenal over 2.5"}, None)

    assert response.status_code == 503
    assert response.json()["detail"] == "Ticket reading is not configured."
