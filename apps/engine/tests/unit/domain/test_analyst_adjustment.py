import math

import pytest

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.analyst_adjustment import (
    AdjustmentFactor,
    Confidence,
    FactorEffect,
    forecast_steps,
    reconcile_team_adjustment,
)

pytestmark = pytest.mark.unit


def effect(factor: AdjustmentFactor, multiplier: float) -> FactorEffect:
    return FactorEffect(
        factor=factor, multiplier=multiplier, reason="Kane is out.", evidence=("home.missing",)
    )


def test_factors_that_multiply_to_the_stated_multiplier_are_accepted() -> None:
    factors = (effect(AdjustmentFactor.PLAYERS, 0.85), effect(AdjustmentFactor.FORM, 0.95))

    adjustment = reconcile_team_adjustment(factors, 0.81, Confidence.MEDIUM)

    assert adjustment.multiplier == pytest.approx(0.85 * 0.95)
    assert adjustment.factors == factors
    assert adjustment.confidence is Confidence.MEDIUM
    assert not adjustment.was_capped


def test_code_uses_the_product_of_the_factors_not_the_stated_total() -> None:
    factors = (effect(AdjustmentFactor.PLAYERS, 0.9),)

    adjustment = reconcile_team_adjustment(factors, 0.91, Confidence.HIGH)

    assert adjustment.multiplier == pytest.approx(0.9)


def test_a_breakdown_that_does_not_reconcile_is_rejected() -> None:
    factors = (effect(AdjustmentFactor.PLAYERS, 0.85), effect(AdjustmentFactor.FORM, 0.95))

    with pytest.raises(DomainError, match="multiply"):
        reconcile_team_adjustment(factors, 0.9, Confidence.LOW)


def test_each_factor_may_appear_only_once() -> None:
    factors = (effect(AdjustmentFactor.NEWS, 0.9), effect(AdjustmentFactor.NEWS, 0.95))

    with pytest.raises(DomainError, match="once"):
        reconcile_team_adjustment(factors, 0.855, Confidence.LOW)


def test_no_factors_means_no_change() -> None:
    adjustment = reconcile_team_adjustment((), 1.0, Confidence.HIGH)

    assert adjustment.multiplier == 1.0
    assert adjustment.factors == ()


def test_no_factors_with_a_change_is_rejected() -> None:
    with pytest.raises(DomainError):
        reconcile_team_adjustment((), 0.9, Confidence.HIGH)


def test_a_non_finite_stated_multiplier_is_rejected() -> None:
    with pytest.raises(DomainError):
        reconcile_team_adjustment((), math.nan, Confidence.HIGH)


def test_a_total_above_the_ceiling_is_capped_and_the_breakdown_still_reconciles() -> None:
    factors = (effect(AdjustmentFactor.NEWS, 1.25), effect(AdjustmentFactor.FORM, 1.2))

    adjustment = reconcile_team_adjustment(factors, 1.5, Confidence.LOW)

    assert adjustment.was_capped
    assert adjustment.multiplier == pytest.approx(1.3)
    assert math.prod(f.multiplier for f in adjustment.factors) == pytest.approx(1.3)
    news, form = adjustment.factors
    assert 1.0 < news.multiplier < 1.25
    assert 1.0 < form.multiplier < 1.2


def test_a_total_below_the_floor_is_capped() -> None:
    factors = (effect(AdjustmentFactor.PLAYERS, 0.75), effect(AdjustmentFactor.LINEUP, 0.8))

    adjustment = reconcile_team_adjustment(factors, 0.6, Confidence.LOW)

    assert adjustment.multiplier == pytest.approx(0.7)
    assert math.prod(f.multiplier for f in adjustment.factors) == pytest.approx(0.7)


@pytest.mark.parametrize("multiplier", [0.6, 1.31, 2.85])
def test_a_single_factor_beyond_the_cap_is_rejected(multiplier: float) -> None:
    # Two extreme factors could multiply to a plausible total, e.g. 2.85 x 0.351 = 1.0.
    factors = (effect(AdjustmentFactor.NEWS, multiplier),)

    with pytest.raises(DomainError, match="between"):
        reconcile_team_adjustment(factors, multiplier, Confidence.LOW)


def test_factors_are_returned_in_display_order() -> None:
    factors = (effect(AdjustmentFactor.FORM, 0.95), effect(AdjustmentFactor.PLAYERS, 0.9))

    adjustment = reconcile_team_adjustment(factors, 0.855, Confidence.MEDIUM)

    assert [f.factor for f in adjustment.factors] == [
        AdjustmentFactor.PLAYERS,
        AdjustmentFactor.FORM,
    ]


def test_forecast_steps_walk_from_the_baseline_to_the_final_number() -> None:
    factors = (effect(AdjustmentFactor.PLAYERS, 0.85), effect(AdjustmentFactor.FORM, 0.95))
    adjustment = reconcile_team_adjustment(factors, 0.8075, Confidence.MEDIUM)

    steps = forecast_steps(2.6, adjustment)

    assert [s.factor for s in steps] == [AdjustmentFactor.PLAYERS, AdjustmentFactor.FORM]
    assert steps[0].goals_before == pytest.approx(2.6)
    assert steps[0].goals_after == pytest.approx(2.21)
    assert steps[0].change == pytest.approx(-0.39)
    assert steps[1].goals_before == pytest.approx(2.21)
    assert steps[-1].goals_after == pytest.approx(2.6 * adjustment.multiplier)


@pytest.mark.parametrize(
    ("multiplier", "reason", "evidence"),
    [
        (0.0, "Kane is out.", ("home.missing",)),
        (math.inf, "Kane is out.", ("home.missing",)),
        (0.9, "  ", ("home.missing",)),
        (0.9, "Kane is out.", ()),
    ],
)
def test_a_factor_needs_a_positive_multiplier_a_reason_and_evidence(
    multiplier: float, reason: str, evidence: tuple[str, ...]
) -> None:
    with pytest.raises(DomainError):
        FactorEffect(
            factor=AdjustmentFactor.PLAYERS, multiplier=multiplier, reason=reason, evidence=evidence
        )
