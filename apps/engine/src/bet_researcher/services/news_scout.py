"""Step 38 of docs/method.md: the Gemini news scout, with Google Search.

Gemini searches the last 7 days of news and writes one finding per line. Code reads the lines,
attaches to each the Google results that support it (from grounding data, never from Gemini's
text) and applies the checks in domain/team_news.py. If the scout fails, the analysis carries
on with the official injury list alone.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from bet_researcher.domain.match_record import require_timezone
from bet_researcher.domain.plain_text import is_plain_text
from bet_researcher.domain.team_news import (
    NEWS_MAX_AGE_DAYS,
    NewsCheck,
    NewsFinding,
    NewsSide,
    NewsSource,
    NewsStatus,
    OfficialAbsence,
    check_findings,
)
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiGateway,
    GeminiReply,
    GeminiRequest,
    SearchWindow,
)
from bet_researcher.services.prompt_library import load_prompt

PROMPT_VERSION = "news_scout.v2"
FINDING_PREFIX = "FINDING"
_FIELD_COUNT = 7
_LIST_MARKERS = "-*• "
# Every character str.splitlines() treats as a line break.
_LINE_BREAKS = "\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
MAX_SUBJECT_CHARS = 80
MAX_CLAIM_CHARS = 400
_CERTAINTY = {"confirmed": True, "rumour": False, "rumor": False}

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ScoutRequest:
    """What code sends the scout: both teams, the competition, kickoff, the official list."""

    home_team: str
    away_team: str
    competition: str
    kickoff: datetime
    official: tuple[OfficialAbsence, ...] = ()

    def __post_init__(self) -> None:
        require_timezone(self.kickoff, "Kickoff")


@dataclass(frozen=True, slots=True)
class NewsScoutResult:
    """The checked findings plus what Google requires the app to show alongside them."""

    check: NewsCheck
    search_queries: tuple[str, ...]
    search_suggestions_html: str | None
    unreadable_lines: tuple[str, ...]
    unavailable_reason: str | None
    prompt_version: str
    model_version: str | None

    @property
    def is_available(self) -> bool:
        return self.unavailable_reason is None


async def scout_news(
    gateway: GeminiGateway, request: ScoutRequest, as_of: datetime
) -> NewsScoutResult:
    """Search for team news. Never raises for Gemini failures: they mark the news unavailable."""
    require_timezone(as_of, "The analysis time")
    prompt = load_prompt(PROMPT_VERSION)
    gemini_request = GeminiRequest(
        system_instruction=prompt.system_instruction,
        prompt=prompt.render(
            home_team=request.home_team,
            away_team=request.away_team,
            competition=request.competition,
            kickoff=request.kickoff.isoformat(timespec="minutes"),
            today=as_of.date().isoformat(),
            official_list=_official_lines(request.official),
        ),
        search=SearchWindow(start=as_of - timedelta(days=NEWS_MAX_AGE_DAYS), end=as_of),
        thinking_level="low",
        include_thoughts=False,
    )
    try:
        reply = await gateway.generate(gemini_request)
    except GeminiError as error:
        logger.warning(
            "News scout unavailable for %s v %s: %s", request.home_team, request.away_team, error
        )
        return NewsScoutResult(
            check=NewsCheck(kept=(), dropped=()),
            search_queries=(),
            search_suggestions_html=None,
            unreadable_lines=(),
            unavailable_reason=str(error),
            prompt_version=PROMPT_VERSION,
            model_version=None,
        )
    findings, unreadable = parse_findings(reply)
    return NewsScoutResult(
        check=check_findings(findings, request.official, as_of.date()),
        search_queries=reply.search_queries,
        search_suggestions_html=reply.search_suggestions_html,
        unreadable_lines=unreadable,
        unavailable_reason=None,
        prompt_version=PROMPT_VERSION,
        model_version=reply.model_version,
    )


def parse_findings(reply: GeminiReply) -> tuple[tuple[NewsFinding, ...], tuple[str, ...]]:
    """Read the FINDING lines, each with the Google sources that ground that line's claim."""
    findings: list[NewsFinding] = []
    unreadable: list[str] = []
    offset = 0
    for line in reply.text.splitlines(keepends=True):
        body = line.rstrip(_LINE_BREAKS)
        start = offset
        offset += len(line)
        content = body.strip().lstrip(_LIST_MARKERS).strip()
        if not content.upper().startswith(FINDING_PREFIX):
            continue
        finding = _parse_line(content, _sources_for(reply, body, start))
        if finding is None:
            unreadable.append(content)
        else:
            findings.append(finding)
    return tuple(findings), tuple(unreadable)


def _parse_line(content: str, sources: tuple[NewsSource, ...]) -> NewsFinding | None:
    fields = [field.strip() for field in content.split("|", _FIELD_COUNT - 1)]
    if len(fields) != _FIELD_COUNT or fields[0].upper() != FINDING_PREFIX:
        return None
    _, side, subject, status, certainty, published, claim = fields
    too_long = len(subject) > MAX_SUBJECT_CHARS or len(claim) > MAX_CLAIM_CHARS
    if too_long or not is_plain_text(f"{subject} {claim}"):
        return None
    try:
        return NewsFinding(
            side=NewsSide(side.casefold()),
            subject=subject,
            status=NewsStatus(status.casefold().replace(" ", "_")),
            is_confirmed=_CERTAINTY[certainty.casefold()],
            published_on=date.fromisoformat(published),
            claim=claim,
            sources=sources,
        )
    except (KeyError, ValueError):  # DomainError is a ValueError
        return None


def _sources_for(reply: GeminiReply, body: str, start: int) -> tuple[NewsSource, ...]:
    """Sources of the spans that ground this line: mostly on the line, and touching its claim.

    "Mostly" (more than half of the span) means one span can ground at most one line, so a
    finding cannot borrow the source of the finding next to it.
    """
    claim_start = _claim_start(body)
    if claim_start is None:
        return ()
    end = start + len(body)
    indices = sorted(
        {
            index
            for span in reply.spans
            if span.overlap(start, end) * 2 > span.end - span.start
            and span.overlap(start + claim_start, end) > 0
            for index in span.source_indices
        }
    )
    return tuple(
        NewsSource(uri=source.uri, title=source.title, domain=source.domain)
        for source in (reply.sources[index] for index in indices if index < len(reply.sources))
    )


def _claim_start(body: str) -> int | None:
    """Where the claim, the last field, starts in the line."""
    position = -1
    for _ in range(_FIELD_COUNT - 1):
        position = body.find("|", position + 1)
        if position < 0:
            return None
    return position + 1


def _official_lines(official: tuple[OfficialAbsence, ...]) -> str:
    if not official:
        return "- none listed"
    return "\n".join(
        f"- {entry.side.value.upper()}: {entry.player} ({entry.status.value})" for entry in official
    )
