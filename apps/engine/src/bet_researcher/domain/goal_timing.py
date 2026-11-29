"""Estimate how a match's expected goals are divided between the two halves."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from bet_researcher.domain.expected_goals import ExpectedGoals
from bet_researcher.domain.history_window import WeightedMatch

DEFAULT_FIRST_HALF_SHARE = 0.45
SHRINKAGE_GOALS = 3.0


@dataclass(frozen=True, slots=True)
class HistoricalGoalEvent:
    """One completed-fixture goal attributed to the provider's scoring team."""

    fixture_id: int
    team_id: int
    elapsed: int
    extra: int | None = None

    @property
    def is_first_half(self) -> bool:
        return self.elapsed <= 45


@dataclass(frozen=True, slots=True)
class GoalEventHistory:
    """Completed fixtures whose event timelines were successfully retrieved."""

    fixture_ids: frozenset[int]
    goals: tuple[HistoricalGoalEvent, ...]


@dataclass(frozen=True, slots=True)
class TeamTimingSample:
    matches: int
    weighted_matches: float
    scoring_first_half_share: float
    conceding_first_half_share: float
    first_half_goal_matches: int
    first_half_scored_matches: int


@dataclass(frozen=True, slots=True)
class GoalTimingProfile:
    """Historical half splits for the two teams in the upcoming fixture."""

    home: TeamTimingSample
    away: TeamTimingSample
    home_expected_first_half_share: float
    away_expected_first_half_share: float

    @property
    def is_reliable(self) -> bool:
        return self.home.matches >= 3 and self.away.matches >= 3


@dataclass(frozen=True, slots=True)
class PeriodExpectedGoals:
    first_half: ExpectedGoals
    second_half: ExpectedGoals


def build_goal_timing_profile(
    *,
    home_team_id: int,
    away_team_id: int,
    home_history: tuple[WeightedMatch, ...],
    away_history: tuple[WeightedMatch, ...],
    events: GoalEventHistory,
) -> GoalTimingProfile:
    """Build opponent-aware first-half shares from complete historical event timelines."""
    by_fixture: dict[int, list[HistoricalGoalEvent]] = defaultdict(list)
    for goal in events.goals:
        by_fixture[goal.fixture_id].append(goal)
    home = _team_sample(home_history, home_team_id, events.fixture_ids, by_fixture)
    away = _team_sample(away_history, away_team_id, events.fixture_ids, by_fixture)
    return GoalTimingProfile(
        home=home,
        away=away,
        home_expected_first_half_share=_mean(
            home.scoring_first_half_share,
            away.conceding_first_half_share,
        ),
        away_expected_first_half_share=_mean(
            away.scoring_first_half_share,
            home.conceding_first_half_share,
        ),
    )


def split_expected_goals(
    expected: ExpectedGoals,
    profile: GoalTimingProfile | None,
) -> PeriodExpectedGoals:
    """Split final expected goals while preserving each team's full-match total exactly."""
    home_share = (
        profile.home_expected_first_half_share if profile is not None else DEFAULT_FIRST_HALF_SHARE
    )
    away_share = (
        profile.away_expected_first_half_share if profile is not None else DEFAULT_FIRST_HALF_SHARE
    )
    first = ExpectedGoals(
        home=expected.home * home_share,
        away=expected.away * away_share,
    )
    return PeriodExpectedGoals(
        first_half=first,
        second_half=ExpectedGoals(
            home=expected.home - first.home,
            away=expected.away - first.away,
        ),
    )


def _team_sample(
    history: tuple[WeightedMatch, ...],
    team_id: int,
    fetched_fixture_ids: frozenset[int],
    by_fixture: Mapping[int, Iterable[HistoricalGoalEvent]],
) -> TeamTimingSample:
    matches = 0
    weighted_matches = 0.0
    scored_first = scored_total = conceded_first = conceded_total = 0.0
    first_half_goal_matches = first_half_scored_matches = 0
    for item in history:
        match = item.match
        if match.fixture_id not in fetched_fixture_ids:
            continue
        goals = tuple(by_fixture.get(match.fixture_id, ()))
        # Exclude incomplete provider timelines rather than silently biasing the split.
        if len(goals) != match.home_goals + match.away_goals:
            continue
        matches += 1
        weighted_matches += item.weight
        has_first = False
        scored_first_in_match = False
        for goal in goals:
            scored_by_team = goal.team_id == team_id
            if scored_by_team:
                scored_total += item.weight
            else:
                conceded_total += item.weight
            if goal.is_first_half:
                has_first = True
                if scored_by_team:
                    scored_first += item.weight
                    scored_first_in_match = True
                else:
                    conceded_first += item.weight
        first_half_goal_matches += int(has_first)
        first_half_scored_matches += int(scored_first_in_match)
    return TeamTimingSample(
        matches=matches,
        weighted_matches=weighted_matches,
        scoring_first_half_share=_shrunk_share(scored_first, scored_total),
        conceding_first_half_share=_shrunk_share(conceded_first, conceded_total),
        first_half_goal_matches=first_half_goal_matches,
        first_half_scored_matches=first_half_scored_matches,
    )


def _shrunk_share(first_half_goals: float, all_goals: float) -> float:
    return (first_half_goals + DEFAULT_FIRST_HALF_SHARE * SHRINKAGE_GOALS) / (
        all_goals + SHRINKAGE_GOALS
    )


def _mean(first: float, second: float) -> float:
    return (first + second) / 2.0
