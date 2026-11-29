"""Translate deterministic Phase 1 facts into Claude's checked Gemini brief."""

import re
from dataclasses import dataclass

from bet_researcher.domain.history_window import WeightedMatch
from bet_researcher.domain.team_news import (
    NewsSide,
    OfficialAbsence,
    OfficialStatus,
)
from bet_researcher.integrations.api_football_models import ApiInjury
from bet_researcher.services.analyst_brief import AnalystBrief, BriefFact
from bet_researcher.services.api_football_fact_sheet_source import LoadedStatisticalFactSheet
from bet_researcher.services.player_evidence import PlayerEvidence, TeamPlayerEvidence
from bet_researcher.services.statistical_fact_sheet import TeamStatisticalFacts

MIN_RELIABLE_HISTORY = 6
_DOUBTFUL_WORDS = frozenset({"doubt", "doubtful", "questionable", "test"})


@dataclass(frozen=True, slots=True)
class AdaptedAnalystInput:
    brief: AnalystBrief
    official_absences: tuple[OfficialAbsence, ...]


def adapt_fact_sheet(loaded: LoadedStatisticalFactSheet) -> AdaptedAnalystInput:
    """Build code-owned evidence lines; Gemini never invents the Phase 1 inputs."""
    sheet = loaded.sheet
    facts: list[BriefFact] = [
        BriefFact(
            "league.scoring",
            "League scoring averages are "
            f"{sheet.league_averages.home_goals:.2f} home goals and "
            f"{sheet.league_averages.away_goals:.2f} away goals per match.",
        )
    ]
    flags: list[str] = []
    official: list[OfficialAbsence] = []
    for side, team in ((NewsSide.HOME, sheet.home), (NewsSide.AWAY, sheet.away)):
        prefix = side.value
        facts.extend(_team_facts(prefix, team))
        player_evidence = (
            loaded.home_player_evidence if side is NewsSide.HOME else loaded.away_player_evidence
        )
        if player_evidence is not None:
            facts.extend(_player_facts(prefix, player_evidence))
        if len(team.history) < MIN_RELIABLE_HISTORY:
            flags.append(
                f"{team.team_name} has only {len(team.history)} relevant historical matches."
            )
        if team.standing is None:
            flags.append(f"No current standing was available for {team.team_name}.")
        for index, injury in enumerate(team.injuries, start=1):
            facts.append(
                BriefFact(
                    f"{prefix}.absence.{index}",
                    _injury_fact(team.team_name, injury),
                )
            )
            official.append(_official_absence(side, injury))

    if loaded.player_evidence_available is False:
        flags.append(
            "Player scoring or recent participation data was only partly available; do not "
            "guess any missing player impact."
        )

    if loaded.goal_timing is not None:
        facts.extend(_goal_timing_facts(loaded))
        if not loaded.goal_timing.is_reliable:
            flags.append(
                "Goal-minute coverage is limited; treat half-specific conclusions carefully."
            )

    if sheet.head_to_head:
        facts.append(_head_to_head_fact(loaded))
    else:
        flags.append("No recent head-to-head match was available.")

    return AdaptedAnalystInput(
        brief=AnalystBrief(
            home_team=sheet.home.team_name,
            away_team=sheet.away.team_name,
            competition=_one_line(loaded.competition_name),
            kickoff=loaded.fixture.fixture.date,
            baseline=sheet.baseline_expected_goals,
            # Phase 1 currently has no validated player-impact model. Injury counts must
            # never be converted into guessed multipliers.
            suggested_home=1.0,
            suggested_away=1.0,
            facts=tuple(facts),
            flags=tuple(flags),
        ),
        official_absences=tuple(official),
    )


def _team_facts(prefix: str, team: TeamStatisticalFacts) -> tuple[BriefFact, ...]:
    facts = [
        BriefFact(
            f"{prefix}.rating",
            f"{team.team_name} attack rating is {team.rating.attack:.2f}, defence rating is "
            f"{team.rating.defence:.2f}, from {team.rating.weighted_games:.2f} weighted games.",
        ),
        BriefFact(f"{prefix}.form", _form_fact(team)),
    ]
    standing = team.standing
    if standing is not None:
        goal_difference = f"{standing.goals_difference:+d}"
        facts.append(
            BriefFact(
                f"{prefix}.standing",
                f"{team.team_name} is rank {standing.rank} with {standing.points} points and "
                f"goal difference {goal_difference}.",
            )
        )
    statistics = team.season_statistics
    played = statistics.fixtures.played.total
    scored = statistics.goals.for_.average.total
    conceded = statistics.goals.against.average.total
    if played is not None and scored is not None and conceded is not None:
        facts.append(
            BriefFact(
                f"{prefix}.season",
                f"{team.team_name} played {played} league matches, averaging {scored} goals "
                f"for and {conceded} goals against.",
            )
        )
    return tuple(facts)


def _form_fact(team: TeamStatisticalFacts) -> str:
    history = team.history
    if not history:
        return f"{team.team_name} has no relevant completed match in the selected window."
    total_weight = sum(item.weight for item in history)
    scored = (
        sum(item.weight * item.match.goals_for(team.team_id) for item in history) / total_weight
    )
    conceded = (
        sum(item.weight * item.match.goals_against(team.team_id) for item in history) / total_weight
    )
    wins, draws, losses = _record(history, team.team_id)
    return (
        f"{team.team_name} has {len(history)} relevant matches: {wins} wins, {draws} draws, "
        f"{losses} losses, {scored:.2f} weighted goals scored and {conceded:.2f} conceded."
    )


def _player_facts(prefix: str, evidence: TeamPlayerEvidence) -> tuple[BriefFact, ...]:
    facts: list[BriefFact] = []
    if evidence.top_three_goal_share is not None:
        facts.append(
            BriefFact(
                f"{prefix}.players.concentration",
                f"{evidence.team_name}'s three leading scorers have provided about "
                f"{evidence.top_three_goal_share:.0%} of the goals in the competition checked.",
            )
        )
    for index, player in enumerate(evidence.players, start=1):
        position = f" {player.position}" if player.position else ""
        share = (
            f", about {player.goal_share:.0%} of the team's goals in that competition"
            if player.goal_share is not None
            else ""
        )
        availability = (
            f" The official list says {player.official_availability}."
            if player.official_availability
            else ""
        )
        facts.append(
            BriefFact(
                f"{prefix}.player.{index}.season",
                f"{player.name} ({evidence.team_name}{position}) has {player.season_goals} "
                f"goals and {player.season_assists} assists in the competition checked, across "
                f"{player.season_appearances} appearances ({player.season_starts} starts){share}."
                f"{availability}",
            )
        )
        if player.recent_matches_checked:
            facts.append(
                BriefFact(
                    f"{prefix}.player.{index}.recent",
                    _recent_player_fact(evidence.team_name, player),
                )
            )
    return tuple(facts)


def _recent_player_fact(team_name: str, player: PlayerEvidence) -> str:
    played_average = (
        f" {team_name} scored around {player.team_goals_per_game_when_played:.1f} goals per "
        "game when he played."
        if player.team_goals_per_game_when_played is not None
        else ""
    )
    missing = ""
    if player.recent_matches_missed >= 2 and player.team_goals_per_game_when_missing is not None:
        missing = (
            f" In the {player.recent_matches_missed} checked matches he missed, {team_name} "
            f"scored around {player.team_goals_per_game_when_missing:.1f} per game."
        )
    elif player.recent_matches_missed == 1:
        missing = " He missed one checked match, which is too little for a firm comparison."
    return (
        f"Across {player.recent_matches_checked} recent matches with player data, "
        f"{player.name} played {player.recent_appearances} and started "
        f"{player.recent_starts}; the team won {player.wins_when_played}, drew "
        f"{player.draws_when_played} and lost {player.losses_when_played} when he played. "
        f"He scored {player.recent_goals}.{played_average}{missing}"
    )


def _record(history: tuple[WeightedMatch, ...], team_id: int) -> tuple[int, int, int]:
    wins = draws = losses = 0
    for item in history:
        scored = item.match.goals_for(team_id)
        conceded = item.match.goals_against(team_id)
        if scored > conceded:
            wins += 1
        elif scored == conceded:
            draws += 1
        else:
            losses += 1
    return wins, draws, losses


def _head_to_head_fact(loaded: LoadedStatisticalFactSheet) -> BriefFact:
    sheet = loaded.sheet
    meetings = sheet.head_to_head
    home_scored = sum(match.goals_for(sheet.home.team_id) for match in meetings) / len(meetings)
    away_scored = sum(match.goals_for(sheet.away.team_id) for match in meetings) / len(meetings)
    return BriefFact(
        "match.head_to_head",
        f"Across {len(meetings)} recent meetings, {sheet.home.team_name} averaged "
        f"{home_scored:.2f} goals and {sheet.away.team_name} averaged {away_scored:.2f} goals.",
    )


def _goal_timing_facts(loaded: LoadedStatisticalFactSheet) -> tuple[BriefFact, ...]:
    timing = loaded.goal_timing
    if timing is None:  # pragma: no cover - guarded by the caller
        return ()
    sheet = loaded.sheet
    return (
        BriefFact(
            "home.goal_timing",
            f"In {timing.home.matches} recent matches with complete goal-minute data, "
            f"{sheet.home.team_name}'s matches had a first-half goal in "
            f"{timing.home.first_half_goal_matches} and they scored before half-time in "
            f"{timing.home.first_half_scored_matches}.",
        ),
        BriefFact(
            "away.goal_timing",
            f"In {timing.away.matches} recent matches with complete goal-minute data, "
            f"{sheet.away.team_name}'s matches had a first-half goal in "
            f"{timing.away.first_half_goal_matches} and they scored before half-time in "
            f"{timing.away.first_half_scored_matches}.",
        ),
    )


def _injury_fact(team_name: str, injury: ApiInjury) -> str:
    reason = _one_line(injury.player.reason or "reason not supplied")
    return (
        f"{team_name} official availability lists {_one_line(injury.player.name)} as "
        f"{_one_line(injury.player.type)}: {reason}."
    )


def _official_absence(side: NewsSide, injury: ApiInjury) -> OfficialAbsence:
    description = f"{injury.player.type} {injury.player.reason or ''}".casefold()
    status = (
        OfficialStatus.DOUBTFUL
        if any(word in description for word in _DOUBTFUL_WORDS)
        else OfficialStatus.OUT
    )
    return OfficialAbsence(side=side, player=_one_line(injury.player.name), status=status)


def _one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()
