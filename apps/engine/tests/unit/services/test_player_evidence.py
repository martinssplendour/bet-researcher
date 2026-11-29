from datetime import UTC, datetime

import pytest

from bet_researcher.domain.history_window import WeightedMatch, WindowTier
from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.integrations.api_football_models import (
    ApiFixturePlayers,
    ApiInjury,
    ApiPlayerStatistics,
)
from bet_researcher.services.player_evidence import (
    build_team_player_evidence,
    recent_fixture_ids,
)

pytestmark = pytest.mark.unit


def _match(
    fixture_id: int,
    *,
    home_team: int,
    away_team: int,
    home_goals: int,
    away_goals: int,
) -> WeightedMatch:
    return WeightedMatch(
        match=MatchRecord(
            fixture_id=fixture_id,
            kickoff=datetime(2026, 11, fixture_id, tzinfo=UTC),
            season=2026,
            competition_id=39,
            home_team_id=home_team,
            away_team_id=away_team,
            home_goals=home_goals,
            away_goals=away_goals,
        ),
        tier=WindowTier.CURRENT_SEASON_THIS_COMPETITION,
        weight=1.0,
    )


def _player(
    player_id: int,
    name: str,
    *,
    appearances: int,
    starts: int,
    minutes: int,
    goals: int,
    assists: int,
    substitute: bool | None = None,
) -> ApiPlayerStatistics:
    return ApiPlayerStatistics.model_validate(
        {
            "player": {"id": player_id, "name": name},
            "statistics": [
                {
                    "games": {
                        "appearences": appearances,
                        "lineups": starts,
                        "minutes": minutes,
                        "position": "F",
                        "substitute": substitute,
                    },
                    "goals": {"total": goals, "assists": assists},
                }
            ],
        }
    )


def _fixture_players(fixture_id: int, *, saka_goals: int | None) -> ApiFixturePlayers:
    players = []
    if saka_goals is not None:
        players.append(
            _player(
                7,
                "Bukayo Saka",
                appearances=1,
                starts=1,
                minutes=90,
                goals=saka_goals,
                assists=0,
                substitute=False,
            ).model_dump(by_alias=True)
        )
    return ApiFixturePlayers.model_validate(
        {
            "team": {"id": 42, "name": "Arsenal"},
            "players": players,
            "fixture": fixture_id,
        }
    )


def _injury() -> ApiInjury:
    return ApiInjury.model_validate(
        {
            "player": {
                "id": 7,
                "name": "Bukayo Saka",
                "type": "Missing Fixture",
                "reason": "Hamstring",
            },
            "team": {"id": 42, "name": "Arsenal"},
            "fixture": {"id": 900},
            "league": {"id": 39, "season": 2026},
        }
    )


def test_builds_scorer_share_availability_and_recent_result_pattern() -> None:
    history = (
        _match(1, home_team=42, away_team=50, home_goals=2, away_goals=0),
        _match(2, home_team=51, away_team=42, home_goals=1, away_goals=0),
        _match(3, home_team=42, away_team=52, home_goals=1, away_goals=1),
        _match(4, home_team=42, away_team=53, home_goals=3, away_goals=1),
    )
    season = (
        _player(7, "Bukayo Saka", appearances=10, starts=9, minutes=810, goals=4, assists=3),
        _player(8, "Kai Havertz", appearances=9, starts=8, minutes=700, goals=3, assists=1),
        _player(9, "Martin Odegaard", appearances=10, starts=10, minutes=880, goals=1, assists=4),
    )
    performances = {
        1: (_fixture_players(1, saka_goals=1),),
        2: (_fixture_players(2, saka_goals=None),),
        3: (_fixture_players(3, saka_goals=0),),
        4: (_fixture_players(4, saka_goals=2),),
    }

    evidence = build_team_player_evidence(
        team_id=42,
        team_name="Arsenal",
        team_goals=10,
        history=history,
        season_players=season,
        fixture_players=performances,
        injuries=(_injury(),),
    )

    saka = next(player for player in evidence.players if player.player_id == 7)
    assert evidence.recent_matches_checked == 4
    assert evidence.top_three_goal_share == pytest.approx(0.8)
    assert saka.goal_share == pytest.approx(0.4)
    assert saka.official_availability == "Missing Fixture: Hamstring"
    assert (saka.recent_appearances, saka.recent_starts, saka.recent_goals) == (3, 3, 3)
    assert (saka.wins_when_played, saka.draws_when_played, saka.losses_when_played) == (2, 1, 0)
    assert saka.team_goals_per_game_when_played == pytest.approx(2.0)
    assert saka.recent_matches_missed == 1
    assert saka.team_goals_per_game_when_missing == pytest.approx(0.0)


def test_recent_fixture_sample_is_bounded_and_deduplicated() -> None:
    home = tuple(
        _match(number, home_team=42, away_team=100 + number, home_goals=1, away_goals=0)
        for number in range(1, 9)
    )
    away = (
        home[-1],
        _match(9, home_team=49, away_team=200, home_goals=2, away_goals=1),
    )

    identifiers = recent_fixture_ids(home, away)

    assert identifiers[:6] == (8, 7, 6, 5, 4, 3)
    assert identifiers[-1] == 9
    assert identifiers.count(8) == 1
