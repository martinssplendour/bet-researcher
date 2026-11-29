"""Steps 43 and 44 of docs/method.md: check Gemini's per-factor breakdown, then cap it.

Gemini gives each team a multiplier and splits it into factors (players, lineup, news,
schedule and motivation, form). The factors must multiply to the multiplier; code then caps
the total. When the cap bites, every factor is shrunk by the same power, so the rows of
"How we reached this forecast" still lead exactly to the final number.
"""

import math
from collections import Counter
from dataclasses import dataclass, replace
from enum import StrEnum

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.expected_goals import DEFAULT_ADJUSTMENT_BOUNDS, AdjustmentBounds

# Rounding slack between Gemini's stated multiplier and the product of its factors.
DEFAULT_BREAKDOWN_TOLERANCE = 0.02


class AdjustmentFactor(StrEnum):
    """One row of "How we reached this forecast". Declared in display order."""

    PLAYERS = "players"
    LINEUP = "lineup"
    NEWS = "news"
    SCHEDULE_MOTIVATION = "schedule_motivation"
    FORM = "form"


_DISPLAY_ORDER = {factor: position for position, factor in enumerate(AdjustmentFactor)}


class Confidence(StrEnum):
    """How sure the analyst is about a team's adjustment."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True, slots=True)
class FactorEffect:
    """One factor's share of a team's multiplier, with the reason and the evidence behind it."""

    factor: AdjustmentFactor
    multiplier: float
    reason: str
    evidence: tuple[str, ...]

    def __post_init__(self) -> None:
        if not math.isfinite(self.multiplier) or self.multiplier <= 0:
            raise DomainError("A factor's multiplier must be a positive, finite number.")
        if not self.reason.strip():
            raise DomainError("Every factor needs a reason.")
        if not self.evidence:
            raise DomainError("Every factor must point to at least one fact or news finding.")


@dataclass(frozen=True, slots=True)
class TeamAdjustment:
    """A team's checked, capped multiplier and the factors that make it up."""

    multiplier: float
    factors: tuple[FactorEffect, ...]
    confidence: Confidence
    was_capped: bool


@dataclass(frozen=True, slots=True)
class ForecastStep:
    """One row of "How we reached this forecast": goals before and after one factor."""

    factor: AdjustmentFactor
    goals_before: float
    goals_after: float

    @property
    def change(self) -> float:
        return self.goals_after - self.goals_before


def reconcile_team_adjustment(
    factors: tuple[FactorEffect, ...],
    stated_multiplier: float,
    confidence: Confidence,
    bounds: AdjustmentBounds = DEFAULT_ADJUSTMENT_BOUNDS,
    tolerance: float = DEFAULT_BREAKDOWN_TOLERANCE,
) -> TeamAdjustment:
    """Accept a breakdown only if it reconciles; the product of the factors is what counts."""
    _require_unique(factors)
    _require_within(factors, bounds)
    product = math.prod((factor.multiplier for factor in factors), start=1.0)
    if not math.isfinite(stated_multiplier) or abs(product - stated_multiplier) > tolerance:
        raise DomainError(
            f"The factors multiply to {product:.3f}, not the stated {stated_multiplier:.3f}."
        )
    ordered = tuple(sorted(factors, key=lambda factor: _DISPLAY_ORDER[factor.factor]))
    capped = bounds.clamp(product)
    if math.isclose(capped, product):
        return TeamAdjustment(product, ordered, confidence, was_capped=False)
    return TeamAdjustment(capped, _rescale(ordered, product, capped), confidence, was_capped=True)


def forecast_steps(baseline_goals: float, adjustment: TeamAdjustment) -> tuple[ForecastStep, ...]:
    """Walk from baseline expected goals to the final number, one factor at a time."""
    steps: list[ForecastStep] = []
    goals = baseline_goals
    for factor in adjustment.factors:
        after = goals * factor.multiplier
        steps.append(ForecastStep(factor.factor, goals, after))
        goals = after
    return tuple(steps)


def _require_unique(factors: tuple[FactorEffect, ...]) -> None:
    repeated = [name for name, count in Counter(f.factor for f in factors).items() if count > 1]
    if repeated:
        raise DomainError(f"Each factor may appear only once; repeated: {', '.join(repeated)}.")


def _require_within(factors: tuple[FactorEffect, ...], bounds: AdjustmentBounds) -> None:
    """No single factor may move a team further than the overall cap allows."""
    outside = [
        f.factor.value for f in factors if not bounds.floor <= f.multiplier <= bounds.ceiling
    ]
    if outside:
        raise DomainError(
            f"Each factor must stay between {bounds.floor} and {bounds.ceiling}; "
            f"outside: {', '.join(outside)}."
        )


def _rescale(
    factors: tuple[FactorEffect, ...], product: float, target: float
) -> tuple[FactorEffect, ...]:
    """Raise every factor to the same power so that together they multiply to `target`."""
    power = math.log(target) / math.log(product)
    return tuple(replace(factor, multiplier=factor.multiplier**power) for factor in factors)
