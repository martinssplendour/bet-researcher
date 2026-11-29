import asyncio
import json
from typing import Any

import pytest

from bet_researcher.domain.selections import Market, MatchPeriod, Selection
from bet_researcher.integrations.gemini_types import GeminiReply
from bet_researcher.services.research_models import ResearchSelection
from bet_researcher.services.selection_resolver import resolve_selections

pytestmark = pytest.mark.unit


def _reply(*predictions: dict[str, object]) -> GeminiReply:
    return GeminiReply(text=json.dumps({"predictions": list(predictions)}))


def test_structured_market_bypasses_gemini(fake_gemini: Any) -> None:
    gateway = fake_gemini()
    original = ResearchSelection(
        selection=Selection(Market.TOTAL_OVER, line=2.5),
        prediction="Over 2.5 goals",
    )

    resolved = asyncio.run(
        resolve_selections(
            gateway,
            home_team="Arsenal",
            away_team="Chelsea",
            selections=(original,),
        )
    )

    assert resolved == (original,)
    assert gateway.requests == []


def test_natural_first_half_market_is_translated_not_priced_by_gemini(
    fake_gemini: Any,
) -> None:
    gateway = fake_gemini(
        _reply(
            {
                "prediction_id": "P1",
                "supported": True,
                "market": "total_over",
                "period": "first_half",
                "line": 0.5,
            }
        )
    )

    (resolved,) = asyncio.run(
        resolve_selections(
            gateway,
            home_team="Arsenal",
            away_team="Chelsea",
            selections=(ResearchSelection(prediction="first half over 0.5"),),
        )
    )

    assert resolved.selection == Selection(
        Market.TOTAL_OVER,
        line=0.5,
        period=MatchPeriod.FIRST_HALF,
    )
    (request,) = gateway.requests
    assert request.response_schema is not None
    assert "first half over 0.5" in request.prompt


def test_duplicate_wording_is_resolved_by_position_without_cross_talk(
    fake_gemini: Any,
) -> None:
    gateway = fake_gemini(
        _reply(
            {
                "prediction_id": "P1",
                "supported": True,
                "market": "total_over",
                "period": "first_half",
                "line": 0.5,
            },
            {
                "prediction_id": "P2",
                "supported": True,
                "market": "total_under",
                "period": "full_time",
                "line": 3.5,
            },
        )
    )
    duplicate = ResearchSelection(prediction="same words")

    first, second = asyncio.run(
        resolve_selections(
            gateway,
            home_team="Arsenal",
            away_team="Chelsea",
            selections=(duplicate, duplicate),
        )
    )

    assert first.selection == Selection(
        Market.TOTAL_OVER,
        line=0.5,
        period=MatchPeriod.FIRST_HALF,
    )
    assert second.selection == Selection(Market.TOTAL_UNDER, line=3.5)


def test_unsupported_market_stays_visible_but_unpriced(fake_gemini: Any) -> None:
    gateway = fake_gemini(
        _reply(
            {
                "prediction_id": "P1",
                "supported": False,
                "reason": "Corners are not calculated from the goals model.",
            }
        )
    )

    (resolved,) = asyncio.run(
        resolve_selections(
            gateway,
            home_team="Arsenal",
            away_team="Chelsea",
            selections=(ResearchSelection(prediction="Arsenal over 6.5 corners"),),
        )
    )

    assert resolved.selection is None
    assert resolved.resolution_error == "Corners are not calculated from the goals model."


def test_malformed_ai_output_fails_closed_without_losing_the_pick(fake_gemini: Any) -> None:
    gateway = fake_gemini(GeminiReply(text="not json"))
    original = ResearchSelection(prediction="first half over 0.5")

    (resolved,) = asyncio.run(
        resolve_selections(
            gateway,
            home_team="Arsenal",
            away_team="Chelsea",
            selections=(original,),
        )
    )

    assert resolved.prediction == original.prediction
    assert resolved.selection is None
    assert resolved.resolution_error
