import pytest

from bet_researcher.services.fact_sheet_adapter import _player_facts
from bet_researcher.services.player_evidence import PlayerEvidence, TeamPlayerEvidence

pytestmark = pytest.mark.unit


def test_player_facts_are_plain_language_and_keep_the_sample_size() -> None:
    player = PlayerEvidence(
        player_id=7,
        name="Bukayo Saka",
        position="F",
        season_appearances=10,
        season_starts=9,
        season_minutes=810,
        season_goals=4,
        season_assists=3,
        goal_share=0.4,
        recent_matches_checked=6,
        recent_appearances=5,
        recent_starts=5,
        recent_goals=3,
        wins_when_played=3,
        draws_when_played=1,
        losses_when_played=1,
        team_goals_per_game_when_played=1.8,
        recent_matches_missed=1,
        team_goals_per_game_when_missing=0.0,
        official_availability="Missing Fixture: Hamstring",
    )
    evidence = TeamPlayerEvidence(
        team_id=42,
        team_name="Arsenal",
        recent_matches_checked=6,
        top_three_goal_share=0.8,
        players=(player,),
    )

    facts = _player_facts("home", evidence)

    assert [fact.fact_id for fact in facts] == [
        "home.players.concentration",
        "home.player.1.season",
        "home.player.1.recent",
    ]
    assert "4 goals and 3 assists in the competition checked" in facts[1].text
    assert "about 40%" in facts[1].text
    assert "official list says Missing Fixture: Hamstring" in facts[1].text
    assert "Across 6 recent matches" in facts[2].text
    assert "won 3, drew 1 and lost 1" in facts[2].text
    assert "too little for a firm comparison" in facts[2].text
