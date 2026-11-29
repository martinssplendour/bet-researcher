import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.analyst_adjustment import AdjustmentFactor, Confidence
from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.team_news import (
    CheckedFinding,
    NewsFinding,
    NewsSide,
    NewsSource,
    NewsStatus,
    OfficialConflict,
)
from bet_researcher.integrations.gemini_types import GeminiError, GeminiReply
from bet_researcher.services.analyst_brief import AnalystBrief, BriefFact, render_brief
from bet_researcher.services.research_models import ResearchSelection
from bet_researcher.services.xg_analyst import AiFallbackReason, run_analyst

pytestmark = pytest.mark.unit

BASELINE = ExpectedGoals(home=2.6, away=0.9)
KANE_NEWS = CheckedFinding(
    finding_id="N1",
    finding=NewsFinding(
        side=NewsSide.HOME,
        subject="Harry Kane",
        status=NewsStatus.OUT,
        is_confirmed=True,
        published_on=date(2026, 11, 26),
        claim="Kane will miss the next two weeks with a hamstring problem.",
        sources=(NewsSource("https://grounding.example/kicker", "kicker.de", "kicker.de"),),
    ),
    conflict=None,
)
BRIEF = AnalystBrief(
    home_team="Bayern",
    away_team="Mainz",
    competition="Bundesliga",
    kickoff=datetime(2026, 11, 28, 14, 30, tzinfo=UTC),
    baseline=BASELINE,
    suggested_home=0.83,
    suggested_away=1.0,
    facts=(
        BriefFact("home.missing", "Missing  Kane OUT 41% of goals · Olise DOUBT 19%"),
        BriefFact("home.without_kane", "Without Kane  1.6 goals/game in 3 games (2.9 with him)"),
        BriefFact("home.form", "Form, last 5  2.2 scored / 0.8 conceded per game (window 2.8)"),
        BriefFact("away.form", "Form, last 5  1.0 scored / 1.6 conceded per game"),
    ),
    flags=("high missing share",),
    news=(KANE_NEWS,),
)


def factor(name: str, multiplier: float, reason: str, *evidence: str) -> dict[str, Any]:
    return {"factor": name, "multiplier": multiplier, "reason": reason, "evidence": list(evidence)}


PLAYERS = factor(
    "players",
    0.85,
    "Bayern scored 1.6 a game in the 3 games Kane missed.",
    "home.without_kane",
    "N1",
)
FORM = factor("form", 0.94, "Bayern scored 2.2 a game in their last 5, down from 2.8.", "home.form")


def answer(
    home_factors: list[dict[str, Any]] | None = None,
    home_multiplier: float = 0.8,
    summary: str = "Kane is out, and Bayern scored 1.6 a game without him.",
    predictions: list[dict[str, Any]] | None = None,
) -> GeminiReply:
    body = {
        "home": {
            "multiplier": home_multiplier,
            "confidence": "medium",
            "factors": [PLAYERS, FORM] if home_factors is None else home_factors,
        },
        "away": {"multiplier": 1.0, "confidence": "high", "factors": []},
        "summary": summary,
        "predictions": predictions or [],
    }
    return GeminiReply(text=json.dumps(body), thoughts=("Weighing Kane.",), model_version="g-1")


def run(gemini: Any, brief: AnalystBrief = BRIEF, **kwargs: Any) -> Any:
    return asyncio.run(run_analyst(gemini, brief, **kwargs))


def test_a_checked_answer_adjusts_expected_goals(fake_gemini: Any) -> None:
    result = run(fake_gemini(answer()))

    assert result.is_ai_adjusted
    assert result.final.home == pytest.approx(2.6 * 0.85 * 0.94)
    assert result.final.away == pytest.approx(0.9)
    assert result.baseline == BASELINE
    assert result.home is not None
    assert [f.factor for f in result.home.factors] == [
        AdjustmentFactor.PLAYERS,
        AdjustmentFactor.FORM,
    ]
    assert result.home.factors[0].evidence == ("home.without_kane", "N1")
    assert result.home.confidence is Confidence.MEDIUM
    assert result.away is not None
    assert result.away.factors == ()
    assert result.summary == "Kane is out, and Bayern scored 1.6 a game without him."
    assert result.thoughts == ("Weighing Kane.",)
    assert result.prompt_version == "xg_analyst.v5"
    assert result.model_version == "g-1"


def test_the_request_sends_the_fact_sheet_without_search_and_streams_thoughts(
    fake_gemini: Any,
) -> None:
    gemini = fake_gemini(answer(), thoughts=("Weighing Kane.", "Checking form."))
    seen: list[str] = []

    async def on_thought(thought: str) -> None:
        seen.append(thought)

    run(gemini, on_thought=on_thought)

    (request,) = gemini.requests
    assert request.search is None
    assert request.response_schema is not None
    assert render_brief(BRIEF) in request.prompt
    assert seen == ["Weighing Kane.", "Checking form."]


def test_free_text_predictions_are_sent_to_gemini_and_checked(fake_gemini: Any) -> None:
    prediction = ResearchSelection(
        prediction="First half over 0.5 goals",
        offered_odds=1.4,
    )
    assessment = {
        "prediction_id": "P1",
        "verdict": "uncertain",
        "confidence": "low",
        "explanation": "The match facts cover full-time scoring but not when goals are scored.",
        "evidence": ["home.form", "away.form"],
    }

    gemini = fake_gemini(answer(predictions=[assessment]))
    result = run(gemini, predictions=(prediction,))

    assert result.prediction_assessments[0].prediction == prediction.prediction
    assert result.prediction_assessments[0].verdict == "uncertain"
    assert result.prediction_assessments[0].evidence_ids == ("home.form", "away.form")
    (request,) = gemini.requests
    assert "P1: First half over 0.5 goals" in request.prompt
    assert "bookmaker odds 1.4" in request.prompt


def test_a_multiplier_beyond_the_cap_is_capped(fake_gemini: Any) -> None:
    deep_cut = [
        factor("players", 0.75, "Kane scores 41% of their goals.", "home.missing"),
        factor("lineup", 0.8, "Olise is a doubt too.", "home.missing"),
    ]

    result = run(fake_gemini(answer(deep_cut, home_multiplier=0.6)))

    assert result.is_ai_adjusted
    assert result.home.was_capped
    assert result.final.home == pytest.approx(2.6 * 0.7)


def test_evidence_ids_may_be_written_in_brackets(fake_gemini: Any) -> None:
    bracketed = [factor("players", 0.8, "Kane is out.", "[N1]", " home.missing ")]

    result = run(fake_gemini(answer(bracketed, home_multiplier=0.8)))

    assert result.home.factors[0].evidence == ("N1", "home.missing")


def test_the_analyst_may_quote_its_own_multipliers(fake_gemini: Any) -> None:
    quoting = [factor("players", 0.85, "Without Kane we cut Bayern to 0.85.", "N1")]

    result = run(fake_gemini(answer(quoting, home_multiplier=0.85)))

    assert result.is_ai_adjusted


def test_ids_with_digits_are_not_read_as_numbers(fake_gemini: Any) -> None:
    brief = replace(BRIEF, facts=(*BRIEF.facts, BriefFact("home.top3", "Top 3 = 74% of goals")))
    citing = [factor("players", 0.85, "As home.top3 shows, the top 3 score 74%.", "home.top3")]

    result = run(fake_gemini(answer(citing, home_multiplier=0.85)), brief)

    assert result.is_ai_adjusted


def test_quoting_a_factor_multiplier_that_is_not_a_final_total_falls_back(
    fake_gemini: Any,
) -> None:
    quoting = [factor("players", 0.85, "We cut Bayern by 0.85 for Kane.", "N1"), FORM]

    result = run(fake_gemini(answer(quoting, home_multiplier=0.8)))

    assert_fallback(result, AiFallbackReason.UNSUPPORTED_NUMBERS)
    assert result.problems == ("0.85",)


@pytest.mark.parametrize(
    "summary",
    ["Read more at https://example.com/kane", "Kane is <b>out</b>", "[source](kicker)"],
)
def test_links_or_markup_in_the_text_fall_back(fake_gemini: Any, summary: str) -> None:
    result = run(fake_gemini(answer(summary=summary)))

    assert_fallback(result, AiFallbackReason.UNSAFE_TEXT)
    assert result.problems == (summary,)


def test_overlong_text_falls_back(fake_gemini: Any) -> None:
    rambling = [factor("players", 0.85, "Kane is out. " * 40, "N1")]

    assert_fallback(
        run(fake_gemini(answer(rambling, home_multiplier=0.85))), AiFallbackReason.INVALID_OUTPUT
    )


def assert_fallback(result: Any, reason: AiFallbackReason) -> None:
    assert not result.is_ai_adjusted
    assert result.fallback is reason
    assert result.final == BASELINE
    assert result.home is None
    assert result.away is None
    assert result.summary is None


def test_gemini_failures_fall_back_to_the_baseline(fake_gemini: Any) -> None:
    result = run(fake_gemini(GeminiError("Gemini took too long to answer.")))

    assert_fallback(result, AiFallbackReason.GEMINI_UNAVAILABLE)
    assert result.problems == ("Gemini took too long to answer.",)
    assert result.thoughts == ()


@pytest.mark.parametrize(
    "reply",
    [
        GeminiReply(text="not json"),
        GeminiReply(text=json.dumps({"home": {}, "away": {}, "summary": ""})),
        answer([factor("weather", 0.9, "Rain.", "home.form")], home_multiplier=0.9),
        answer([factor("players", 0.9, " ", "home.form")], home_multiplier=0.9),
        answer([factor("players", 0.9, "Kane is out.")], home_multiplier=0.9),
        answer([factor("players", -0.9, "Kane is out.", "N1")], home_multiplier=-0.9),
    ],
)
def test_malformed_answers_fall_back(fake_gemini: Any, reply: GeminiReply) -> None:
    assert_fallback(run(fake_gemini(reply)), AiFallbackReason.INVALID_OUTPUT)


def test_evidence_that_is_not_on_the_sheet_falls_back(fake_gemini: Any) -> None:
    unknown = [factor("players", 0.8, "Kane is out.", "N1", "home.injuries", "N7")]

    result = run(fake_gemini(answer(unknown, home_multiplier=0.8)))

    assert_fallback(result, AiFallbackReason.UNKNOWN_EVIDENCE)
    assert result.problems == ("N7", "home.injuries")
    assert result.thoughts == ("Weighing Kane.",)


def test_a_breakdown_that_does_not_multiply_to_the_total_falls_back(fake_gemini: Any) -> None:
    result = run(fake_gemini(answer(home_multiplier=0.6)))

    assert_fallback(result, AiFallbackReason.BREAKDOWN_MISMATCH)


def test_repeating_a_factor_falls_back(fake_gemini: Any) -> None:
    twice = [factor("players", 0.9, "Kane is out.", "N1"), factor("players", 0.9, "Olise.", "N1")]

    assert_fallback(
        run(fake_gemini(answer(twice, home_multiplier=0.81))), AiFallbackReason.BREAKDOWN_MISMATCH
    )


def test_invented_numbers_fall_back(fake_gemini: Any) -> None:
    result = run(fake_gemini(answer(summary="Kane has 17 goals; Bayern win 65% at home.")))

    assert_fallback(result, AiFallbackReason.UNSUPPORTED_NUMBERS)
    assert result.problems == ("17", "65")


def test_a_blank_summary_is_left_out(fake_gemini: Any) -> None:
    assert run(fake_gemini(answer(summary="  "))).summary is None


def test_the_fact_sheet_lists_facts_flags_and_checked_news() -> None:
    flagged = replace(KANE_NEWS, conflict=OfficialConflict.NOT_ON_OFFICIAL_LIST)

    sheet = render_brief(replace(BRIEF, news=(flagged,)))

    assert (
        "MATCH      Bayern (home) vs Mainz (away) · Bundesliga · kickoff 2026-11-28 14:30 UTC"
        in sheet
    )
    assert "BASELINE   Bayern 2.60 · Mainz 0.90 expected goals" in sheet
    assert "SUGGESTED  Bayern ×0.83 · Mainz ×1.00" in sheet
    assert "[home.form] Form, last 5" in sheet
    assert "- high missing share" in sheet
    assert (
        "[N1] Bayern · Harry Kane · out · confirmed · 2026-11-26 · kicker.de: "
        '"Kane will miss the next two weeks with a hamstring problem." ⚠ not on official list'
    ) in sheet


def test_the_fact_sheet_says_when_there_are_no_flags_or_news() -> None:
    sheet = render_brief(replace(BRIEF, flags=(), news=()))

    assert "FLAGS\n- none" in sheet
    assert sheet.endswith("- none found")


def test_the_fact_sheet_says_when_the_news_search_failed() -> None:
    sheet = render_brief(replace(BRIEF, news=(), news_available=False))

    assert "unavailable: the news search failed" in sheet


def test_evidence_ids_cover_facts_and_news() -> None:
    assert BRIEF.evidence_ids == {
        "home.missing",
        "home.without_kane",
        "home.form",
        "away.form",
        "N1",
    }


@pytest.mark.parametrize(
    ("fact_id", "text"),
    [("Home.Form", "x"), ("n1", "x"), ("", "x"), ("home.form", " "), ("home.form", "a\nb")],
)
def test_facts_need_a_lowercase_id_and_one_line_of_text(fact_id: str, text: str) -> None:
    with pytest.raises(DomainError):
        BriefFact(fact_id, text)


@pytest.mark.parametrize(
    "changes",
    [
        {"kickoff": datetime(2026, 11, 28, 14, 30)},  # noqa: DTZ001
        {"suggested_home": 0.0},
        {"suggested_away": float("nan")},
        {"facts": (BriefFact("home.form", "a"), BriefFact("home.form", "b"))},
    ],
)
def test_a_brief_is_validated(changes: dict[str, Any]) -> None:
    with pytest.raises(DomainError):
        replace(BRIEF, **changes)
