"""The analyst's input: the one-page fact sheet (step 42) plus the checked news (step 39).

Phase 1 code produces the facts; this module renders them into the exact text Gemini reads.
That same text is what the number check compares against, so Gemini can only use numbers it
was shown.
"""

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.match_record import require_timezone
from bet_researcher.domain.team_news import CheckedFinding, NewsSide, OfficialConflict

_FACT_ID = re.compile(r"[a-z][a-z0-9_.-]*")
_NEWS_ID = re.compile(r"n\d+")
_CONFLICT_NOTES = {
    OfficialConflict.CONTRADICTS_OFFICIAL_LIST: " ⚠ contradicts official list",
    OfficialConflict.NOT_ON_OFFICIAL_LIST: " ⚠ not on official list",
}


@dataclass(frozen=True, slots=True)
class BriefFact:
    """One line of the fact sheet, with an id the analyst cites as evidence (home.form)."""

    fact_id: str
    text: str

    def __post_init__(self) -> None:
        if not _FACT_ID.fullmatch(self.fact_id) or _NEWS_ID.fullmatch(self.fact_id):
            raise DomainError(f"Fact id {self.fact_id!r} must look like home.form.")
        if not self.text.strip() or "\n" in self.text:
            raise DomainError("A fact is one non-empty line of text.")


@dataclass(frozen=True, slots=True)
class AnalystBrief:
    """Everything the analyst may use for one match."""

    home_team: str
    away_team: str
    competition: str
    kickoff: datetime
    baseline: ExpectedGoals
    suggested_home: float
    suggested_away: float
    facts: tuple[BriefFact, ...]
    flags: tuple[str, ...] = ()
    news: tuple[CheckedFinding, ...] = ()
    news_available: bool = True

    def __post_init__(self) -> None:
        require_timezone(self.kickoff, "Kickoff")
        for multiplier in (self.suggested_home, self.suggested_away):
            if not math.isfinite(multiplier) or multiplier <= 0:
                raise DomainError("Suggested multipliers must be positive, finite numbers.")
        ids = [fact.fact_id for fact in self.facts]
        if len(ids) != len(set(ids)):
            raise DomainError("Fact ids must be unique.")

    @property
    def evidence_ids(self) -> frozenset[str]:
        """The ids the analyst may cite: every fact and every checked news finding."""
        return frozenset(
            [fact.fact_id for fact in self.facts] + [item.finding_id for item in self.news]
        )


def render_brief(brief: AnalystBrief) -> str:
    """The fact sheet exactly as Gemini reads it."""
    home, away = brief.home_team, brief.away_team
    kickoff = brief.kickoff.astimezone(UTC)
    return "\n".join(
        [
            f"MATCH      {home} (home) vs {away} (away) · {brief.competition} · "
            f"kickoff {kickoff:%Y-%m-%d %H:%M} UTC",
            f"BASELINE   {home} {brief.baseline.home:.2f} · {away} {brief.baseline.away:.2f} "
            "expected goals",
            f"SUGGESTED  {home} ×{brief.suggested_home:.2f} · {away} ×{brief.suggested_away:.2f} "
            "(from missing players)",
            "",
            "FACTS",
            *(f"[{fact.fact_id}] {fact.text}" for fact in brief.facts),
            "",
            "FLAGS",
            *([f"- {flag}" for flag in brief.flags] or ["- none"]),
            "",
            "NEWS (every source checked against Google Search results)",
            *_news_lines(brief),
        ]
    )


def _news_lines(brief: AnalystBrief) -> list[str]:
    if not brief.news_available:
        return ["- unavailable: the news search failed, so rely on the official list only"]
    if not brief.news:
        return ["- none found"]
    teams = {
        NewsSide.HOME: brief.home_team,
        NewsSide.AWAY: brief.away_team,
        NewsSide.MATCH: "match",
    }
    lines = []
    for item in brief.news:
        finding = item.finding
        sources = ", ".join(source.domain or source.title for source in finding.sources)
        certainty = "confirmed" if finding.is_confirmed else "rumour"
        note = _CONFLICT_NOTES.get(item.conflict, "") if item.conflict is not None else ""
        lines.append(
            f"[{item.finding_id}] {teams[finding.side]} · {finding.subject}"
            f" · {finding.status.value} · {certainty} · {finding.published_on.isoformat()}"
            f" · {sources}: "
            f'"{finding.claim}"{note}'
        )
    return lines
