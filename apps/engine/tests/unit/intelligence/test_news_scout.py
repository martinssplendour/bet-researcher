import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.team_news import (
    DropReason,
    NewsSide,
    NewsStatus,
    OfficialAbsence,
    OfficialConflict,
    OfficialStatus,
)
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiReply,
    GroundedSpan,
    GroundingSource,
)
from bet_researcher.services.news_scout import ScoutRequest, parse_findings, scout_news

pytestmark = pytest.mark.unit

AS_OF = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
KICKOFF = datetime(2026, 11, 28, 14, 30, tzinfo=UTC)
SOURCES = (
    GroundingSource("https://grounding.example/kicker", "kicker.de", "kicker.de"),
    GroundingSource("https://grounding.example/bild", "bild.de", "bild.de"),
)
KANE = "FINDING | HOME | Harry Kane | out | confirmed | 2026-11-26 | Kane misses two weeks."
OLISE = "- FINDING | HOME | Michael Olise | doubtful | rumour | 2026-11-25 | Olise may not start."
REQUEST = ScoutRequest(
    home_team="Bayern",
    away_team="Mainz",
    competition="Bundesliga",
    kickoff=KICKOFF,
    official=(OfficialAbsence(NewsSide.HOME, "H. Kane", OfficialStatus.OUT),),
)


def grounded(lines: list[str], supported: dict[int, tuple[int, ...]]) -> GeminiReply:
    """A scout reply whose `supported` lines are grounded by the given source indices."""
    spans: list[GroundedSpan] = []
    offset = 0
    for number, line in enumerate(lines):
        if number in supported:
            spans.append(GroundedSpan(offset, offset + len(line), supported[number]))
        offset += len(line) + 1
    return GeminiReply(
        text="\n".join(lines),
        sources=SOURCES,
        spans=tuple(spans),
        search_queries=("Bayern Mainz team news",),
        search_suggestions_html="<div>chips</div>",
        model_version="gemini-test-001",
    )


def test_the_request_searches_the_last_seven_days_and_lists_the_official_absences(
    fake_gemini: Any,
) -> None:
    gemini = fake_gemini(grounded(["NO FINDINGS"], {}))

    asyncio.run(scout_news(gemini, REQUEST, AS_OF))

    (request,) = gemini.requests
    assert request.search is not None
    assert request.search.end == AS_OF
    assert request.search.start == AS_OF - timedelta(days=7)
    assert request.response_schema is None
    for expected in (
        "Bayern (HOME) vs Mainz (AWAY)",
        "Bundesliga",
        "2026-11-28T14:30",
        "Today: 2026-11-27",
    ):
        assert expected in request.prompt
    assert "- HOME: H. Kane (out)" in request.prompt


def test_an_empty_official_list_is_stated(fake_gemini: Any) -> None:
    gemini = fake_gemini(grounded(["NO FINDINGS"], {}))
    request = ScoutRequest("Bayern", "Mainz", "Bundesliga", KICKOFF)

    asyncio.run(scout_news(gemini, request, AS_OF))

    assert "- none listed" in gemini.requests[0].prompt


def test_grounded_findings_are_read_checked_and_flagged(fake_gemini: Any) -> None:
    reply = grounded(["Here is what I found:", KANE, OLISE, "NO MORE"], {1: (0,), 2: (1, 0)})

    result = asyncio.run(scout_news(fake_gemini(reply), REQUEST, AS_OF))

    kane, olise = result.check.kept
    assert kane.finding_id == "N1"
    assert kane.finding.subject == "Harry Kane"
    assert kane.finding.status is NewsStatus.OUT
    assert kane.finding.is_confirmed
    assert kane.finding.published_on == date(2026, 11, 26)
    assert [s.uri for s in kane.finding.sources] == ["https://grounding.example/kicker"]
    assert kane.conflict is None
    assert not olise.finding.is_confirmed
    assert [s.domain for s in olise.finding.sources] == ["kicker.de", "bild.de"]
    assert olise.conflict is OfficialConflict.NOT_ON_OFFICIAL_LIST
    assert result.is_available
    assert result.search_queries == ("Bayern Mainz team news",)
    assert result.search_suggestions_html == "<div>chips</div>"
    assert result.prompt_version == "news_scout.v2"
    assert result.model_version == "gemini-test-001"


def test_a_finding_without_google_grounding_is_dropped(fake_gemini: Any) -> None:
    result = asyncio.run(scout_news(fake_gemini(grounded([KANE], {})), REQUEST, AS_OF))

    assert result.check.kept == ()
    assert result.check.dropped[0].reason is DropReason.NO_SOURCE


@pytest.mark.parametrize(
    "line",
    [
        "FINDING | HOME | Harry Kane | injured | confirmed | 2026-11-26 | Out.",
        "FINDING | HOME | Harry Kane | out | maybe | 2026-11-26 | Out.",
        "FINDING | HOME | Harry Kane | out | confirmed | last Tuesday | Out.",
        "FINDING | BOTH | Harry Kane | out | confirmed | 2026-11-26 | Out.",
        "FINDING | HOME | Harry Kane | out | confirmed | 2026-11-26",
        "FINDINGS: | HOME | Harry Kane | out | confirmed | 2026-11-26 | Out.",
        "FINDING | HOME |  | out | confirmed | 2026-11-26 | Out.",
    ],
)
def test_malformed_finding_lines_are_kept_aside_as_unreadable(line: str) -> None:
    findings, unreadable = parse_findings(grounded([line], {0: (0,)}))

    assert findings == ()
    assert unreadable == (line,)


def test_statuses_and_certainty_are_read_case_insensitively() -> None:
    line = "FINDING | away | Jonathan Burkardt | Likely Rested | Rumor | 2026-11-26 | Rest likely."

    (finding,), _ = parse_findings(grounded([line], {0: (0,)}))

    assert finding.side is NewsSide.AWAY
    assert finding.status is NewsStatus.LIKELY_RESTED
    assert not finding.is_confirmed


def test_a_failed_search_marks_the_news_unavailable(fake_gemini: Any) -> None:
    gemini = fake_gemini(GeminiError("Gemini took too long to answer."))

    result = asyncio.run(scout_news(gemini, REQUEST, AS_OF))

    assert not result.is_available
    assert result.unavailable_reason == "Gemini took too long to answer."
    assert result.check.kept == ()


def test_kickoff_and_analysis_time_need_a_time_zone(fake_gemini: Any) -> None:
    with pytest.raises(DomainError):
        ScoutRequest("Bayern", "Mainz", "Bundesliga", datetime(2026, 11, 28, 14, 30))  # noqa: DTZ001
    with pytest.raises(DomainError):
        asyncio.run(scout_news(fake_gemini(), REQUEST, datetime(2026, 11, 27, 9)))  # noqa: DTZ001


def test_a_source_spanning_two_lines_grounds_only_the_line_it_mostly_covers() -> None:
    other = OLISE.removeprefix("- ")
    text = f"{KANE}\n{other}"
    span = GroundedSpan(0, len(KANE) + 4, (0,))  # all of Kane's line, 3 characters of Olise's

    kane, olise = parse_findings(GeminiReply(text=text, sources=SOURCES, spans=(span,)))[0]

    assert [s.domain for s in kane.sources] == ["kicker.de"]
    assert olise.sources == ()


def test_a_source_covering_only_the_line_prefix_does_not_ground_the_claim() -> None:
    prefix = GroundedSpan(0, KANE.rfind("|"), (0,))

    (finding,), _ = parse_findings(GeminiReply(text=KANE, sources=SOURCES, spans=(prefix,)))

    assert finding.sources == ()


@pytest.mark.parametrize(
    "claim",
    [
        "Details at https://example.com/kane",
        "Kane is <b>out</b>",
        "Kane is out. " * 40,
    ],
)
def test_findings_with_links_markup_or_overlong_claims_are_unreadable(claim: str) -> None:
    line = f"FINDING | HOME | Harry Kane | out | confirmed | 2026-11-26 | {claim}"

    findings, unreadable = parse_findings(grounded([line], {0: (0,)}))

    assert findings == ()
    assert len(unreadable) == 1


def test_unicode_line_separators_end_a_line() -> None:
    reply = grounded([KANE + "\u2028"], {0: (0,)})

    (finding,), _ = parse_findings(reply)

    assert finding.claim == "Kane misses two weeks."
