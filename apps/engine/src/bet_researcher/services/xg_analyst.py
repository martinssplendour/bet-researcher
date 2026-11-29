"""Steps 43 and 44 of docs/method.md: the Gemini analyst turns the fact sheet into final goals.

One call, without search, with a fixed JSON answer. The production API reports workflow-stage
progress, not model thought summaries. Code then checks the answer: its format, its evidence ids,
that each team's factors multiply to its multiplier, and that every number in its text is on the
fact sheet. Multipliers
are capped at 0.7-1.3. If any check fails, or Gemini is unavailable, the forecast falls back to
the statistical baseline and records why: Gemini can never move the mathematics further than the
caps allow.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.analyst_adjustment import (
    AdjustmentFactor,
    Confidence,
    FactorEffect,
    TeamAdjustment,
    reconcile_team_adjustment,
)
from bet_researcher.domain.expected_goals import (
    DEFAULT_ADJUSTMENT_BOUNDS,
    AdjustmentBounds,
    ExpectedGoals,
    apply_adjustment,
)
from bet_researcher.domain.number_check import allowed_numbers, unsupported_numbers
from bet_researcher.domain.plain_text import is_plain_text
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiGateway,
    GeminiRequest,
    ThoughtCallback,
)
from bet_researcher.services.analyst_brief import AnalystBrief, render_brief
from bet_researcher.services.prompt_library import load_prompt
from bet_researcher.services.research_models import PredictionAssessment, ResearchSelection

PROMPT_VERSION = "xg_analyst.v5"
MAX_REASON_CHARS = 400
MAX_SUMMARY_CHARS = 800
MAX_EVIDENCE_ITEMS = 10
MAX_PREDICTIONS = 6

logger = logging.getLogger(__name__)


class AiFallbackReason(StrEnum):
    """Why the forecast stayed at the statistical baseline."""

    GEMINI_UNAVAILABLE = "gemini_unavailable"
    INVALID_OUTPUT = "invalid_output"
    UNKNOWN_EVIDENCE = "unknown_evidence"
    BREAKDOWN_MISMATCH = "breakdown_mismatch"
    UNSUPPORTED_NUMBERS = "unsupported_numbers"
    UNSAFE_TEXT = "unsafe_text"


@dataclass(frozen=True, slots=True)
class AnalystResult:
    """Final expected goals and how they were reached, or the baseline and why."""

    baseline: ExpectedGoals
    final: ExpectedGoals
    home: TeamAdjustment | None
    away: TeamAdjustment | None
    summary: str | None
    thoughts: tuple[str, ...]
    fallback: AiFallbackReason | None
    problems: tuple[str, ...]
    prompt_version: str
    model_version: str | None
    prediction_assessments: tuple[PredictionAssessment, ...] = ()

    @property
    def is_ai_adjusted(self) -> bool:
        return self.fallback is None


class _FactorOutput(BaseModel):
    factor: Literal["players", "lineup", "news", "schedule_motivation", "form"]
    multiplier: float
    reason: str = Field(max_length=MAX_REASON_CHARS)
    evidence: list[str] = Field(max_length=MAX_EVIDENCE_ITEMS)


class _TeamOutput(BaseModel):
    multiplier: float
    confidence: Literal["low", "medium", "high"]
    factors: list[_FactorOutput]


class _PredictionOutput(BaseModel):
    prediction_id: str = Field(max_length=8)
    verdict: Literal["looks_likely", "uncertain", "looks_unlikely"]
    confidence: Literal["low", "medium", "high"]
    explanation: str = Field(min_length=1, max_length=MAX_REASON_CHARS)
    evidence: list[str] = Field(default_factory=list, max_length=MAX_EVIDENCE_ITEMS)


class _AnalystOutput(BaseModel):
    home: _TeamOutput
    away: _TeamOutput
    summary: str = Field(max_length=MAX_SUMMARY_CHARS)
    predictions: list[_PredictionOutput] = Field(default_factory=list, max_length=MAX_PREDICTIONS)


class _RejectedError(Exception):
    """Internal: the answer failed a check."""

    def __init__(self, reason: AiFallbackReason, problems: tuple[str, ...]) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.problems = problems


async def run_analyst(
    gateway: GeminiGateway,
    brief: AnalystBrief,
    on_thought: ThoughtCallback | None = None,
    bounds: AdjustmentBounds = DEFAULT_ADJUSTMENT_BOUNDS,
    predictions: tuple[ResearchSelection, ...] = (),
) -> AnalystResult:
    """Ask Gemini for each team's multiplier; never raises for Gemini failures."""
    prompt = load_prompt(PROMPT_VERSION)
    sheet = render_brief(brief)
    request = GeminiRequest(
        system_instruction=prompt.system_instruction,
        prompt=prompt.render(
            fact_sheet=sheet,
            predictions=_render_predictions(predictions),
        ),
        response_schema=_AnalystOutput.model_json_schema(),
        thinking_level="low",
        include_thoughts=on_thought is not None,
    )
    try:
        reply = await gateway.generate(request, on_thought)
    except GeminiError as error:
        return _fallback(
            brief,
            AiFallbackReason.GEMINI_UNAVAILABLE,
            (str(error),),
            (),
            None,
            predictions,
        )
    try:
        home, away, summary, assessments = _checked(reply.text, brief, sheet, bounds, predictions)
    except _RejectedError as rejection:
        logger.warning(
            "Analyst answer rejected (%s): %s", rejection.reason, "; ".join(rejection.problems)
        )
        return _fallback(
            brief,
            rejection.reason,
            rejection.problems,
            reply.thoughts,
            reply.model_version,
            predictions,
        )
    return AnalystResult(
        baseline=brief.baseline,
        final=apply_adjustment(brief.baseline, home.multiplier, away.multiplier, bounds),
        home=home,
        away=away,
        summary=summary,
        thoughts=reply.thoughts,
        fallback=None,
        problems=(),
        prompt_version=PROMPT_VERSION,
        model_version=reply.model_version,
        prediction_assessments=assessments,
    )


def _checked(
    text: str,
    brief: AnalystBrief,
    sheet: str,
    bounds: AdjustmentBounds,
    predictions: tuple[ResearchSelection, ...],
) -> tuple[
    TeamAdjustment,
    TeamAdjustment,
    str | None,
    tuple[PredictionAssessment, ...],
]:
    try:
        output = _AnalystOutput.model_validate_json(text)
        home_factors, away_factors = _factors(output.home), _factors(output.away)
    except (ValidationError, DomainError) as error:
        raise _RejectedError(AiFallbackReason.INVALID_OUTPUT, (str(error),)) from error
    cited = {item for factor in (*home_factors, *away_factors) for item in factor.evidence}
    unknown = tuple(sorted(cited - brief.evidence_ids))
    if unknown:
        raise _RejectedError(AiFallbackReason.UNKNOWN_EVIDENCE, unknown)
    try:
        home = _reconciled(home_factors, output.home, bounds)
        away = _reconciled(away_factors, output.away, bounds)
    except DomainError as error:
        raise _RejectedError(AiFallbackReason.BREAKDOWN_MISMATCH, (str(error),)) from error
    _check_text(output.summary, home, away, brief, sheet)
    assessments = _prediction_assessments(
        output.predictions,
        predictions,
        brief,
        sheet,
        home,
        away,
    )
    return home, away, output.summary.strip() or None, assessments


def _render_predictions(predictions: tuple[ResearchSelection, ...]) -> str:
    if not predictions:
        return "- none"
    return "\n".join(
        f"- P{index}: {item.prediction}"
        + (f" · bookmaker odds {item.offered_odds:g}" if item.offered_odds is not None else "")
        for index, item in enumerate(predictions, start=1)
    )


def _prediction_assessments(
    outputs: list[_PredictionOutput],
    predictions: tuple[ResearchSelection, ...],
    brief: AnalystBrief,
    sheet: str,
    home: TeamAdjustment,
    away: TeamAdjustment,
) -> tuple[PredictionAssessment, ...]:
    by_id = {item.prediction_id.upper(): item for item in outputs}
    allowed_ids = brief.evidence_ids
    allowed = allowed_numbers(
        "\n".join((sheet, _render_predictions(predictions))),
        ignored=tuple(allowed_ids),
    ) | _final_multipliers(home, away)
    assessments: list[PredictionAssessment] = []
    for index, prediction in enumerate(predictions, start=1):
        item = by_id.get(f"P{index}")
        if item is None:
            assessments.append(_unavailable_prediction(prediction))
            continue
        evidence = tuple(cited for raw in item.evidence if (cited := raw.strip(" []")))
        unknown = set(evidence) - allowed_ids
        invented = unsupported_numbers(
            item.explanation,
            allowed,
            tuple(allowed_ids),
        )
        if unknown or not is_plain_text(item.explanation) or invented:
            assessments.append(_unavailable_prediction(prediction))
            continue
        assessments.append(
            PredictionAssessment(
                prediction=prediction.prediction,
                verdict=item.verdict,
                confidence=item.confidence,
                explanation=item.explanation.strip(),
                evidence_ids=evidence,
            )
        )
    return tuple(assessments)


def _unavailable_prediction(prediction: ResearchSelection) -> PredictionAssessment:
    return PredictionAssessment(
        prediction=prediction.prediction,
        verdict="unavailable",
        confidence="low",
        explanation=(
            "The available evidence was not strong enough to assess this prediction reliably."
        ),
    )


def _check_text(
    summary: str, home: TeamAdjustment, away: TeamAdjustment, brief: AnalystBrief, sheet: str
) -> None:
    """Plain text only, and every number on the sheet or one of the final multipliers."""
    texts = [summary, *(factor.reason for factor in (*home.factors, *away.factors))]
    unsafe = tuple(text for text in texts if not is_plain_text(text))
    if unsafe:
        raise _RejectedError(AiFallbackReason.UNSAFE_TEXT, unsafe)
    ids = tuple(brief.evidence_ids)
    allowed = allowed_numbers(sheet, ignored=ids) | _final_multipliers(home, away)
    invented = tuple(
        dict.fromkeys(number for t in texts for number in unsupported_numbers(t, allowed, ids))
    )
    if invented:
        raise _RejectedError(AiFallbackReason.UNSUPPORTED_NUMBERS, invented)


def _factors(team: _TeamOutput) -> tuple[FactorEffect, ...]:
    return tuple(
        FactorEffect(
            factor=AdjustmentFactor(factor.factor),
            multiplier=factor.multiplier,
            reason=factor.reason.strip(),
            evidence=tuple(cited for item in factor.evidence if (cited := item.strip(" []"))),
        )
        for factor in team.factors
    )


def _reconciled(
    factors: tuple[FactorEffect, ...], team: _TeamOutput, bounds: AdjustmentBounds
) -> TeamAdjustment:
    return reconcile_team_adjustment(
        factors, team.multiplier, Confidence(team.confidence), bounds=bounds
    )


def _final_multipliers(home: TeamAdjustment, away: TeamAdjustment) -> frozenset[Decimal]:
    """Gemini may quote each team's final, capped multiplier, to 2 decimals. Nothing else."""
    return frozenset(Decimal(f"{team.multiplier:.2f}") for team in (home, away))


def _fallback(
    brief: AnalystBrief,
    reason: AiFallbackReason,
    problems: tuple[str, ...],
    thoughts: tuple[str, ...],
    model_version: str | None,
    predictions: tuple[ResearchSelection, ...] = (),
) -> AnalystResult:
    return AnalystResult(
        baseline=brief.baseline,
        final=brief.baseline,
        home=None,
        away=None,
        summary=None,
        thoughts=thoughts,
        fallback=reason,
        problems=problems,
        prompt_version=PROMPT_VERSION,
        model_version=model_version,
        prediction_assessments=tuple(_unavailable_prediction(item) for item in predictions),
    )
