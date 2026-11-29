"""Steps 46-47 of docs/method.md: the chance a pick, or several picks on one match, wins."""

import math
from collections.abc import Sequence

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.scoreline_model import ScorelineTable
from bet_researcher.domain.selections import MatchPeriod, Selection


def selection_probability(table: ScorelineTable, selection: Selection) -> float:
    """Chance one pick wins: the sum of every scoreline where it wins."""
    return joint_probability(table, (selection,))


def joint_probability(table: ScorelineTable, selections: Sequence[Selection]) -> float:
    """Chance every pick wins together.

    Picks on the same match are linked (a home win usually comes with goals), so they are
    settled together on each scoreline rather than multiplied.
    """
    if not selections:
        raise DomainError("Give at least one selection.")
    return math.fsum(
        probability
        for home_goals, away_goals, probability in table.iter_cells()
        if all(selection.wins(home_goals, away_goals) for selection in selections)
    )


def timed_joint_probability(
    first_half: ScorelineTable,
    second_half: ScorelineTable,
    selections: Sequence[Selection],
) -> float:
    """Chance every full-time or half selection wins in one coherent match simulation.

    The two halves use their own goal estimates. Full-time selections are settled from the sum
    of both halves, so linked selections are never incorrectly multiplied together.
    """
    if not selections:
        raise DomainError("Give at least one selection.")
    return math.fsum(
        first_probability * second_probability
        for first_home, first_away, first_probability in first_half.iter_cells()
        for second_home, second_away, second_probability in second_half.iter_cells()
        if all(
            selection.wins(
                *_period_score(
                    selection.period,
                    first_home,
                    first_away,
                    second_home,
                    second_away,
                )
            )
            for selection in selections
        )
    )


def _period_score(
    period: MatchPeriod,
    first_home: int,
    first_away: int,
    second_home: int,
    second_away: int,
) -> tuple[int, int]:
    if period is MatchPeriod.FIRST_HALF:
        return first_home, first_away
    if period is MatchPeriod.SECOND_HALF:
        return second_home, second_away
    return first_home + second_home, first_away + second_away
