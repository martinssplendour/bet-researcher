"""Immutable contracts between the analysis pipeline, API and research workflow."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol, runtime_checkable

from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.selections import (
    Market,
    MatchPeriod,
    Selection,
    describe_selection,
)

type Confidence = Literal["low", "medium", "high"]
type ResearchSide = Literal["home", "away", "match"]
type PredictionVerdict = Literal["looks_likely", "uncertain", "looks_unlikely", "unavailable"]
type ProgressReporter = Callable[[str, int, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ResearchSelection:
    """One pick: already structured, or natural language waiting for AI interpretation."""

    selection: Selection | None = None
    prediction: str = ""
    offered_odds: float | None = None
    resolution_error: str | None = None

    def __post_init__(self) -> None:
        text = self.prediction.strip()
        if not text and self.selection is None:
            raise ValueError("A research selection needs a market or natural-language prediction.")
        if not text and self.selection is not None:
            object.__setattr__(self, "prediction", describe_selection(self.selection))
        elif text != self.prediction:
            object.__setattr__(self, "prediction", text)


@dataclass(frozen=True, slots=True)
class MatchResearchInput:
    """Validated match identity and optional structured or natural-language predictions."""

    client_match_id: str
    fixture_id: int | None
    home_team: str
    away_team: str
    kickoff: datetime | None
    selections: tuple[ResearchSelection, ...]


@dataclass(frozen=True, slots=True)
class ForecastFactor:
    """One explainable multiplier contributing to the final goal forecast."""

    label: str
    effect: float
    reason: str
    side: ResearchSide = "match"
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ResearchSource:
    """One Google-grounded source supporting a checked team-news claim."""

    uri: str
    title: str
    domain: str | None = None


@dataclass(frozen=True, slots=True)
class ResearchFinding:
    """A dated, source-backed fact retained in the short-lived report."""

    finding_id: str
    side: ResearchSide
    subject: str
    status: str
    claim: str
    published_on: date
    confirmed: bool
    conflict: str | None
    sources: tuple[ResearchSource, ...]


@dataclass(frozen=True, slots=True)
class ResearchEvidenceFact:
    """One deterministic fact Gemini was allowed to cite in its explanation."""

    fact_id: str
    text: str


@dataclass(frozen=True, slots=True)
class GoalsAnalysis:
    """Phase 2 handoff: evidence-backed expected goals, never market probabilities."""

    baseline: ExpectedGoals
    final: ExpectedGoals
    confidence: Confidence
    home_summary: str
    away_summary: str
    model_version: str
    factors: tuple[ForecastFactor, ...] = ()
    evidence_facts: tuple[ResearchEvidenceFact, ...] = ()
    findings: tuple[ResearchFinding, ...] = ()
    search_suggestions_html: str | None = None
    resolved_fixture_id: int | None = None
    resolved_home_team: str | None = None
    resolved_away_team: str | None = None
    resolved_kickoff: datetime | None = None
    analysis_summary: str = ""
    prediction_assessments: tuple["PredictionAssessment", ...] = ()
    resolved_selections: tuple[ResearchSelection, ...] = ()
    first_half_expected_goals: ExpectedGoals | None = None
    second_half_expected_goals: ExpectedGoals | None = None


class GoalsAnalysisPipeline(Protocol):
    """Boundary Claude's Phase 2 service implements."""

    async def analyze(
        self,
        match: MatchResearchInput,
        progress: ProgressReporter,
    ) -> GoalsAnalysis: ...


@runtime_checkable
class BatchPreparingGoalsPipeline(Protocol):
    """Optional optimization for sharing provider calls across one submitted ticket."""

    async def prepare(self, matches: tuple[MatchResearchInput, ...]) -> None: ...


@dataclass(frozen=True, slots=True)
class ScorelineForecast:
    home_goals: int
    away_goals: int
    probability: float


@dataclass(frozen=True, slots=True)
class SelectionForecast:
    prediction: str
    offered_odds: float | None
    market: Market | None
    period: MatchPeriod | None
    line: float | None
    score: tuple[int, int] | None
    probability: float | None
    fair_odds: float | None
    value_edge: float | None
    value_verdict: str | None
    verdict: str
    confidence: Confidence
    explanation: str
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PredictionAssessment:
    prediction: str
    verdict: PredictionVerdict
    confidence: Confidence
    explanation: str
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MatchResearchReport:
    client_match_id: str
    fixture_id: int | None
    home_team: str
    away_team: str
    kickoff: datetime
    baseline_expected_goals: ExpectedGoals
    expected_goals: ExpectedGoals
    confidence: Confidence
    home_summary: str
    away_summary: str
    factors: tuple[ForecastFactor, ...]
    evidence_facts: tuple[ResearchEvidenceFact, ...]
    findings: tuple[ResearchFinding, ...]
    search_suggestions_html: str | None
    selections: tuple[SelectionForecast, ...]
    joint_probability: float | None
    joint_fair_odds: float | None
    top_scorelines: tuple[ScorelineForecast, ...]
    model_version: str
    calculated_at: datetime
    analysis_summary: str = ""
    first_half_expected_goals: ExpectedGoals | None = None
    second_half_expected_goals: ExpectedGoals | None = None
