"""Build checked player scoring and recent participation evidence.

Season totals identify who carries a team's goals. A deliberately small recent-match
sample then records whether those players actually played when the team won, drew or
lost. The output contains observations and sample sizes, not guessed player effects.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from bet_researcher.domain.history_window import WeightedMatch
from bet_researcher.integrations.api_football_models import (
    ApiFixturePlayers,
    ApiInjury,
    ApiPlayerStatistics,
)

MAX_RECENT_PLAYER_MATCHES = 6
MAX_FEATURED_PLAYERS = 6


@dataclass(frozen=True, slots=True)
class PlayerEvidence:
    player_id: int
    name: str
    position: str | None
    season_appearances: int
    season_starts: int
    season_minutes: int
    season_goals: int
    season_assists: int
    goal_share: float | None
    recent_matches_checked: int
    recent_appearances: int
    recent_starts: int
    recent_goals: int
    wins_when_played: int
    draws_when_played: int
    losses_when_played: int
    team_goals_per_game_when_played: float | None
    recent_matches_missed: int
    team_goals_per_game_when_missing: float | None
    official_availability: str | None = None


@dataclass(frozen=True, slots=True)
class TeamPlayerEvidence:
    team_id: int
    team_name: str
    recent_matches_checked: int
    top_three_goal_share: float | None
    players: tuple[PlayerEvidence, ...]


@dataclass(frozen=True, slots=True)
class _SeasonLine:
    player_id: int
    name: str
    position: str | None
    appearances: int
    starts: int
    minutes: int
    goals: int
    assists: int


def recent_fixture_ids(
    home_history: tuple[WeightedMatch, ...],
    away_history: tuple[WeightedMatch, ...],
) -> tuple[int, ...]:
    """Return a deduplicated recent sample for both teams."""
    identifiers: list[int] = []
    for history in (home_history, away_history):
        newest = sorted(
            history,
            key=lambda item: (item.match.kickoff, item.match.fixture_id),
            reverse=True,
        )[:MAX_RECENT_PLAYER_MATCHES]
        identifiers.extend(item.match.fixture_id for item in newest)
    return tuple(dict.fromkeys(identifiers))


def build_team_player_evidence(
    *,
    team_id: int,
    team_name: str,
    team_goals: int | None,
    history: tuple[WeightedMatch, ...],
    season_players: tuple[ApiPlayerStatistics, ...],
    fixture_players: Mapping[int, tuple[ApiFixturePlayers, ...]],
    injuries: tuple[ApiInjury, ...],
) -> TeamPlayerEvidence:
    """Combine provider-validated season totals with recent match participation."""
    season = tuple(
        line
        for player in season_players
        if (line := _season_line(player)) is not None and line.appearances > 0
    )
    featured = _featured_players(season, injuries)
    recent = tuple(
        sorted(
            history,
            key=lambda item: (item.match.kickoff, item.match.fixture_id),
            reverse=True,
        )[:MAX_RECENT_PLAYER_MATCHES]
    )
    checked = sum(
        _team_block(fixture_players.get(item.match.fixture_id, ()), team_id) is not None
        for item in recent
    )
    recorded_player_goals = sum(line.goals for line in season)
    total_goals = (
        team_goals if team_goals is not None and team_goals > 0 else recorded_player_goals or None
    )
    players = tuple(
        _player_evidence(
            line=line,
            team_id=team_id,
            team_goals=total_goals,
            recent=recent,
            fixture_players=fixture_players,
            injuries=injuries,
        )
        for line in featured
    )
    top_three_goals = sum(line.goals for line in sorted(season, key=_scorer_rank)[:3])
    concentration = top_three_goals / total_goals if total_goals else None
    return TeamPlayerEvidence(
        team_id=team_id,
        team_name=team_name,
        recent_matches_checked=checked,
        top_three_goal_share=concentration,
        players=players,
    )


def _season_line(player: ApiPlayerStatistics) -> _SeasonLine | None:
    if not player.statistics:
        return None
    games = tuple(line.games for line in player.statistics)
    return _SeasonLine(
        player_id=player.player.id,
        name=player.player.name,
        position=next((game.position for game in games if game.position), None),
        appearances=sum(game.appearances or 0 for game in games),
        starts=sum(game.lineups or 0 for game in games),
        minutes=sum(game.minutes or 0 for game in games),
        goals=sum(line.goals.total or 0 for line in player.statistics),
        assists=sum(line.goals.assists or 0 for line in player.statistics),
    )


def _featured_players(
    season: tuple[_SeasonLine, ...], injuries: tuple[ApiInjury, ...]
) -> tuple[_SeasonLine, ...]:
    selected: dict[int, _SeasonLine] = {}
    for line in sorted(season, key=_scorer_rank)[:4]:
        selected[line.player_id] = line
    for line in sorted(season, key=_starter_rank):
        selected.setdefault(line.player_id, line)
        if len(selected) >= MAX_FEATURED_PLAYERS:
            break
    injury_ids = {injury.player.id for injury in injuries}
    injury_names = {_normalise_name(injury.player.name) for injury in injuries}
    for line in season:
        if line.player_id in injury_ids or _normalise_name(line.name) in injury_names:
            selected[line.player_id] = line
    return tuple(sorted(selected.values(), key=_scorer_rank))


def _player_evidence(
    *,
    line: _SeasonLine,
    team_id: int,
    team_goals: int | None,
    recent: tuple[WeightedMatch, ...],
    fixture_players: Mapping[int, tuple[ApiFixturePlayers, ...]],
    injuries: tuple[ApiInjury, ...],
) -> PlayerEvidence:
    appearances = starts = recent_goals = wins = draws = losses = 0
    played_team_goals: list[int] = []
    missing_team_goals: list[int] = []
    checked = 0
    for item in recent:
        blocks = fixture_players.get(item.match.fixture_id, ())
        block = _team_block(blocks, team_id)
        if block is None:
            continue
        checked += 1
        performance = next(
            (player for player in block.players if player.player.id == line.player_id),
            None,
        )
        played, started, goals = _match_contribution(performance)
        if not played:
            missing_team_goals.append(item.match.goals_for(team_id))
            continue
        appearances += 1
        starts += int(started)
        recent_goals += goals
        played_team_goals.append(item.match.goals_for(team_id))
        scored = item.match.goals_for(team_id)
        conceded = item.match.goals_against(team_id)
        if scored > conceded:
            wins += 1
        elif scored == conceded:
            draws += 1
        else:
            losses += 1
    return PlayerEvidence(
        player_id=line.player_id,
        name=line.name,
        position=line.position,
        season_appearances=line.appearances,
        season_starts=line.starts,
        season_minutes=line.minutes,
        season_goals=line.goals,
        season_assists=line.assists,
        goal_share=line.goals / team_goals if team_goals else None,
        recent_matches_checked=checked,
        recent_appearances=appearances,
        recent_starts=starts,
        recent_goals=recent_goals,
        wins_when_played=wins,
        draws_when_played=draws,
        losses_when_played=losses,
        team_goals_per_game_when_played=_average(played_team_goals),
        recent_matches_missed=len(missing_team_goals),
        team_goals_per_game_when_missing=_average(missing_team_goals),
        official_availability=_availability(line, injuries),
    )


def _match_contribution(player: ApiPlayerStatistics | None) -> tuple[bool, bool, int]:
    if player is None:
        return False, False, 0
    played = any(
        (line.games.appearances or 0) > 0
        or (line.games.minutes or 0) > 0
        or line.games.substitute is False
        for line in player.statistics
    )
    started = any(
        (line.games.lineups or 0) > 0 or line.games.substitute is False
        for line in player.statistics
    )
    goals = sum(line.goals.total or 0 for line in player.statistics) if played else 0
    return played, started, goals


def _team_block(blocks: tuple[ApiFixturePlayers, ...], team_id: int) -> ApiFixturePlayers | None:
    return next((block for block in blocks if block.team.id == team_id), None)


def _availability(line: _SeasonLine, injuries: tuple[ApiInjury, ...]) -> str | None:
    normalised = _normalise_name(line.name)
    injury = next(
        (
            item
            for item in injuries
            if item.player.id == line.player_id or _normalise_name(item.player.name) == normalised
        ),
        None,
    )
    if injury is None:
        return None
    detail = injury.player.reason.strip() if injury.player.reason else "reason not supplied"
    return f"{injury.player.type}: {detail}"


def _scorer_rank(line: _SeasonLine) -> tuple[int, int, int, int, str]:
    return (-line.goals, -line.assists, -line.starts, -line.minutes, line.name.casefold())


def _starter_rank(line: _SeasonLine) -> tuple[int, int, int, str]:
    return (-line.starts, -line.minutes, -line.appearances, line.name.casefold())


def _average(values: list[int]) -> float | None:
    return sum(values) / len(values) if values else None


def _normalise_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())
