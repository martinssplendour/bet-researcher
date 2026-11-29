import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.team_news import NewsSide, OfficialAbsence, OfficialStatus
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiReply,
    GroundedSpan,
    GroundingSource,
)
from bet_researcher.services.analyst_brief import AnalystBrief, BriefFact
from bet_researcher.services.match_intelligence import (
    NEWS_CONFLICT_FLAG,
    NEWS_UNAVAILABLE_FLAG,
    research_match,
)
from bet_researcher.services.xg_analyst import AiFallbackReason

pytestmark = pytest.mark.unit

AS_OF = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
BRIEF = AnalystBrief(
    home_team="Bayern",
    away_team="Mainz",
    competition="Bundesliga",
    kickoff=datetime(2026, 11, 28, 14, 30, tzinfo=UTC),
    baseline=ExpectedGoals(home=2.6, away=0.9),
    suggested_home=0.83,
    suggested_away=1.0,
    facts=(BriefFact("home.missing", "Missing  Kane OUT 41% of goals"),),
)
OFFICIAL = (OfficialAbsence(NewsSide.HOME, "H. Kane", OfficialStatus.OUT),)
OLISE = "FINDING | HOME | Michael Olise | doubtful | rumour | 2026-11-26 | Olise may miss out."


def scout_reply(text: str = OLISE) -> GeminiReply:
    return GeminiReply(
        text=text,
        sources=(GroundingSource("https://grounding.example/kicker", "kicker.de", "kicker.de"),),
        spans=(GroundedSpan(0, len(text), (0,)),),
    )


def analyst_reply(evidence: str = "N1") -> GeminiReply:
    body = {
        "home": {
            "multiplier": 0.9,
            "confidence": "low",
            "factors": [
                {
                    "factor": "news",
                    "multiplier": 0.9,
                    "reason": "Olise may miss out.",
                    "evidence": [evidence],
                }
            ],
        },
        "away": {"multiplier": 1.0, "confidence": "high", "factors": []},
        "summary": "Olise is a doubt on top of Kane being out.",
    }
    return GeminiReply(text=json.dumps(body))


def test_checked_news_reaches_the_analyst_with_its_flag(fake_gemini: Any) -> None:
    gemini = fake_gemini(scout_reply(), analyst_reply())

    result = asyncio.run(research_match(gemini, BRIEF, OFFICIAL, AS_OF))

    scout_request, analyst_request = gemini.requests
    assert scout_request.search is not None
    assert "- HOME: H. Kane (out)" in scout_request.prompt
    assert "[N1] Bayern · Michael Olise · doubtful · rumour" in analyst_request.prompt
    assert f"- {NEWS_CONFLICT_FLAG}" in analyst_request.prompt
    assert result.news.check.kept[0].finding.subject == "Michael Olise"
    assert result.analysis.is_ai_adjusted
    assert result.analysis.final.home == pytest.approx(2.6 * 0.9)


def test_without_news_the_analyst_still_runs_on_the_official_list(fake_gemini: Any) -> None:
    gemini = fake_gemini(
        GeminiError("Gemini could not be reached (ConnectError)."), analyst_reply("home.missing")
    )

    result = asyncio.run(research_match(gemini, BRIEF, OFFICIAL, AS_OF))

    analyst_request = gemini.requests[1]
    assert not result.news.is_available
    assert f"- {NEWS_UNAVAILABLE_FLAG}" in analyst_request.prompt
    assert "unavailable: the news search failed" in analyst_request.prompt
    assert result.analysis.is_ai_adjusted


def test_news_that_agrees_with_the_official_list_adds_no_flag(fake_gemini: Any) -> None:
    kane = "FINDING | HOME | Harry Kane | out | confirmed | 2026-11-26 | Kane is out."
    gemini = fake_gemini(scout_reply(kane), analyst_reply())

    asyncio.run(research_match(gemini, BRIEF, OFFICIAL, AS_OF))

    assert "FLAGS\n- none" in gemini.requests[1].prompt


def test_both_steps_failing_leaves_the_baseline(fake_gemini: Any) -> None:
    gemini = fake_gemini(GeminiError("down"), GeminiError("down"))

    result = asyncio.run(research_match(gemini, BRIEF, OFFICIAL, AS_OF))

    assert result.analysis.fallback is AiFallbackReason.GEMINI_UNAVAILABLE
    assert result.analysis.final == BRIEF.baseline
