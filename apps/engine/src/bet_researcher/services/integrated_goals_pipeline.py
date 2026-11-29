"""The concrete Phase 1 -> Phase 2 -> Phase 3 goals-analysis boundary."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from bet_researcher.domain.analyst_adjustment import Confidence as TeamConfidence
from bet_researcher.domain.analyst_adjustment import TeamAdjustment
from bet_researcher.domain.goal_timing import split_expected_goals
from bet_researcher.domain.team_news import CheckedFinding
from bet_researcher.integrations.gemini_types import GeminiGateway
from bet_researcher.services.api_football_fact_sheet_source import (
    LoadedStatisticalFactSheet,
)
from bet_researcher.services.fact_sheet_adapter import adapt_fact_sheet
from bet_researcher.services.match_intelligence import research_match as research_intelligence
from bet_researcher.services.research_models import (
    Confidence,
    ForecastFactor,
    GoalsAnalysis,
    MatchResearchInput,
    ProgressReporter,
    ResearchEvidenceFact,
    ResearchFinding,
    ResearchSide,
    ResearchSource,
)
from bet_researcher.services.selection_resolver import resolve_selections

type Clock = Callable[[], datetime]
_CONFIDENCE_RANK = {
    TeamConfidence.LOW: 0,
    TeamConfidence.MEDIUM: 1,
    TeamConfidence.HIGH: 2,
}


class StatisticalFactSheetSource(Protocol):
    async def prepare(self, matches: tuple[MatchResearchInput, ...]) -> None: ...

    async def load(self, match: MatchResearchInput) -> LoadedStatisticalFactSheet: ...


class IntegratedGoalsAnalysisPipeline:
    """Load deterministic evidence, apply bounded Gemini analysis, return goal xG only."""

    def __init__(
        self,
        source: StatisticalFactSheetSource,
        gemini: GeminiGateway,
        *,
        clock: Clock | None = None,
    ) -> None:
        self._source = source
        self._gemini = gemini
        self._clock = clock or (lambda: datetime.now(UTC))

    async def prepare(self, matches: tuple[MatchResearchInput, ...]) -> None:
        """Share fixture and injury calls across every match submitted together."""
        await self._source.prepare(matches)

    async def analyze(
        self,
        match: MatchResearchInput,
        progress: ProgressReporter,
    ) -> GoalsAnalysis:
        await progress(
            "evidence",
            12,
            "Resolving the fixture, recent results and player scoring evidence.",
        )
        loaded = await self._source.load(match)
        await progress("markets", 42, "Understanding each prediction in plain language.")
        resolved_selections = await resolve_selections(
            self._gemini,
            home_team=loaded.fixture.teams.home.name,
            away_team=loaded.fixture.teams.away.name,
            selections=match.selections,
        )
        await progress("baseline", 50, "Building the statistical expected-goals baseline.")
        adapted = adapt_fact_sheet(loaded)
        await progress("team_news", 62, "Checking recent team news against official absences.")
        intelligence = await research_intelligence(
            self._gemini,
            adapted.brief,
            adapted.official_absences,
            self._clock(),
            predictions=resolved_selections,
        )
        await progress("analysis", 80, "Applying checked, capped adjustments to expected goals.")

        result = intelligence.analysis
        home = result.home
        away = result.away
        adjusted = home is not None and away is not None and result.fallback is None
        confidence: Confidence = _combined_confidence(home, away) if adjusted else "low"
        periods = split_expected_goals(result.final, loaded.goal_timing)
        return GoalsAnalysis(
            baseline=result.baseline,
            final=result.final,
            confidence=confidence,
            home_summary=_team_summary(home, result.summary, adjusted),
            away_summary=_team_summary(away, result.summary, adjusted),
            model_version=result.model_version or "statistical-baseline",
            factors=_factors(home, away),
            evidence_facts=tuple(
                ResearchEvidenceFact(fact_id=fact.fact_id, text=fact.text)
                for fact in adapted.brief.facts
            ),
            findings=_findings(intelligence.news.check.kept),
            search_suggestions_html=intelligence.news.search_suggestions_html,
            resolved_fixture_id=loaded.fixture.fixture.id,
            resolved_home_team=loaded.fixture.teams.home.name,
            resolved_away_team=loaded.fixture.teams.away.name,
            resolved_kickoff=loaded.fixture.fixture.date,
            analysis_summary=_analysis_summary(result.summary, adjusted),
            prediction_assessments=result.prediction_assessments,
            resolved_selections=resolved_selections,
            first_half_expected_goals=periods.first_half,
            second_half_expected_goals=periods.second_half,
        )


def _combined_confidence(home: TeamAdjustment | None, away: TeamAdjustment | None) -> Confidence:
    if home is None or away is None:
        return "low"
    weakest = min((home.confidence, away.confidence), key=_CONFIDENCE_RANK.__getitem__)
    return weakest.value


def _team_summary(
    team: TeamAdjustment | None,
    match_summary: str | None,
    adjusted: bool,
) -> str:
    if not adjusted or team is None:
        return (
            "Recent results support this goal estimate, and no reliable update gave a clear "
            "reason to change it."
        )
    reasons = tuple(factor.reason.strip() for factor in team.factors if factor.reason.strip())
    if reasons:
        return " ".join(reasons)
    return match_summary or "Nothing reliable suggested changing this team's goal estimate."


def _analysis_summary(match_summary: str | None, adjusted: bool) -> str:
    if adjusted and match_summary:
        return match_summary.strip()
    return (
        "Recent scoring records support these goal estimates. No reliable injury or team-news "
        "update was strong enough to change the forecast."
    )


def _factors(
    home: TeamAdjustment | None, away: TeamAdjustment | None
) -> tuple[ForecastFactor, ...]:
    rows: list[ForecastFactor] = []
    teams: tuple[tuple[ResearchSide, TeamAdjustment | None], ...] = (
        ("home", home),
        ("away", away),
    )
    for side, team in teams:
        if team is None:
            continue
        rows.extend(
            ForecastFactor(
                label=factor.factor.value.replace("_", " "),
                effect=factor.multiplier,
                reason=factor.reason,
                side=side,
                evidence_ids=factor.evidence,
            )
            for factor in team.factors
        )
    return tuple(rows)


def _findings(checked: tuple[CheckedFinding, ...]) -> tuple[ResearchFinding, ...]:
    rows: list[ResearchFinding] = []
    for item in checked:
        finding = item.finding
        conflict = item.conflict
        rows.append(
            ResearchFinding(
                finding_id=item.finding_id,
                side=finding.side.value,
                subject=finding.subject,
                status=finding.status.value,
                claim=finding.claim,
                published_on=finding.published_on,
                confirmed=finding.is_confirmed,
                conflict=conflict.value if conflict is not None else None,
                sources=tuple(
                    ResearchSource(
                        uri=source.uri,
                        title=source.title,
                        domain=source.domain,
                    )
                    for source in finding.sources
                ),
            )
        )
    return tuple(rows)
