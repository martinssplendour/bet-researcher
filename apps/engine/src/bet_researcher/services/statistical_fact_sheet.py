"""Build the deterministic Phase 1 handoff consumed by the Phase 2 analyst."""

from dataclasses import dataclass
from datetime import datetime

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.expected_goals import ExpectedGoals, baseline_expected_goals
from bet_researcher.domain.history_window import WeightedMatch, WindowRequest, select_history_window
from bet_researcher.domain.league_averages import LeagueAverages, blended_league_averages
from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.domain.team_ratings import TeamRating, rate_team
from bet_researcher.integrations.api_football_analysis_models import (
    ApiFixtureOdds,
    ApiStandingEntry,
    ApiStandings,
    ApiTeamStatistics,
)
from bet_researcher.integrations.api_football_models import ApiFixture, ApiInjury


@dataclass(frozen=True, slots=True)
class TeamStatisticalFacts:
    team_id: int
    team_name: str
    history: tuple[WeightedMatch, ...]
    rating: TeamRating
    season_statistics: ApiTeamStatistics
    standing: ApiStandingEntry | None
    injuries: tuple[ApiInjury, ...]


@dataclass(frozen=True, slots=True)
class StatisticalFactSheet:
    """Provider-validated evidence and the code-only expected-goals baseline."""

    fixture_id: int
    competition_id: int
    season: int
    league_averages: LeagueAverages
    home: TeamStatisticalFacts
    away: TeamStatisticalFacts
    baseline_expected_goals: ExpectedGoals
    head_to_head: tuple[MatchRecord, ...]
    odds: tuple[ApiFixtureOdds, ...]


def build_statistical_fact_sheet(
    *,
    fixture: ApiFixture,
    historical_matches: tuple[MatchRecord, ...],
    standings: tuple[ApiStandings, ...],
    home_statistics: ApiTeamStatistics,
    away_statistics: ApiTeamStatistics,
    injuries: tuple[ApiInjury, ...],
    head_to_head: tuple[MatchRecord, ...],
    odds: tuple[ApiFixtureOdds, ...],
) -> StatisticalFactSheet:
    """Compute the baseline once; Phase 2 may only apply bounded adjustments to it."""
    kickoff = fixture.fixture.date
    season = fixture.league.season
    competition_id = fixture.league.id
    prior_matches = tuple(match for match in historical_matches if match.kickoff < kickoff)
    current_league = tuple(
        match
        for match in prior_matches
        if match.competition_id == competition_id and match.season == season
    )
    previous_league = tuple(
        match
        for match in prior_matches
        if match.competition_id == competition_id and match.season == season - 1
    )
    entries = _standing_entries(standings)
    team_count = len({entry.team.id for entry in entries})
    if team_count < 2:
        raise DomainError("A fact sheet needs standings for at least two teams.")
    league_averages = blended_league_averages(
        current_league,
        previous_league,
        matches_per_round=max(team_count // 2, 1),
    )

    home = _team_facts(
        team_id=fixture.teams.home.id,
        team_name=fixture.teams.home.name,
        statistics=home_statistics,
        matches=prior_matches,
        entries=entries,
        injuries=injuries,
        competition_id=competition_id,
        season=season,
        fixture_id=fixture.fixture.id,
        kickoff=kickoff,
        league_averages=league_averages,
    )
    away = _team_facts(
        team_id=fixture.teams.away.id,
        team_name=fixture.teams.away.name,
        statistics=away_statistics,
        matches=prior_matches,
        entries=entries,
        injuries=injuries,
        competition_id=competition_id,
        season=season,
        fixture_id=fixture.fixture.id,
        kickoff=kickoff,
        league_averages=league_averages,
    )
    return StatisticalFactSheet(
        fixture_id=fixture.fixture.id,
        competition_id=competition_id,
        season=season,
        league_averages=league_averages,
        home=home,
        away=away,
        baseline_expected_goals=baseline_expected_goals(
            home.rating,
            away.rating,
            league_averages,
        ),
        head_to_head=head_to_head,
        odds=odds,
    )


def _team_facts(
    *,
    team_id: int,
    team_name: str,
    statistics: ApiTeamStatistics,
    matches: tuple[MatchRecord, ...],
    entries: tuple[ApiStandingEntry, ...],
    injuries: tuple[ApiInjury, ...],
    competition_id: int,
    season: int,
    fixture_id: int,
    kickoff: datetime,
    league_averages: LeagueAverages,
) -> TeamStatisticalFacts:
    if statistics.team.id != team_id:
        raise DomainError("Team statistics do not match the fixture.")
    window = select_history_window(
        matches,
        WindowRequest(
            team_id=team_id,
            competition_id=competition_id,
            season=season,
            before=kickoff,
        ),
    )
    return TeamStatisticalFacts(
        team_id=team_id,
        team_name=team_name,
        history=window,
        rating=rate_team(window, team_id, league_averages),
        season_statistics=statistics,
        standing=next((entry for entry in entries if entry.team.id == team_id), None),
        injuries=tuple(
            injury
            for injury in injuries
            if injury.fixture.id == fixture_id and injury.team.id == team_id
        ),
    )


def _standing_entries(standings: tuple[ApiStandings, ...]) -> tuple[ApiStandingEntry, ...]:
    return tuple(
        entry for response in standings for group in response.league.standings for entry in group
    )
