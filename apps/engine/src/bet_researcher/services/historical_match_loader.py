"""Load the completed matches needed for a two-season match analysis."""

from dataclasses import dataclass
from typing import Protocol

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.match_record import MatchRecord


class CompletedMatchSource(Protocol):
    """Minimum provider behaviour required by the historical loader."""

    async def completed_matches(
        self,
        *,
        season: int,
        team_id: int | None = None,
        league_id: int | None = None,
    ) -> tuple[MatchRecord, ...]: ...


@dataclass(frozen=True, slots=True)
class HistoricalMatchRequest:
    home_team_id: int
    away_team_id: int
    league_id: int
    current_season: int
    previous_season: int

    def __post_init__(self) -> None:
        if min(self.home_team_id, self.away_team_id, self.league_id) <= 0:
            raise DomainError("Team and league IDs must be positive.")
        if self.home_team_id == self.away_team_id:
            raise DomainError("A match needs two different teams.")
        if self.previous_season != self.current_season - 1:
            raise DomainError("Previous season must immediately precede current season.")


async def load_historical_matches(
    source: CompletedMatchSource, request: HistoricalMatchRequest
) -> tuple[MatchRecord, ...]:
    """Load team cross-competition history plus league matches, once per fixture."""
    matches: dict[int, MatchRecord] = {}
    # Current-season team calls add cup and continental games. Previous-season team
    # calls are intentionally omitted: the window only admits last season's league,
    # which the league request already supplies. This saves two provider calls/match.
    for team_id in (request.home_team_id, request.away_team_id):
        for match in await source.completed_matches(team_id=team_id, season=request.current_season):
            matches.setdefault(match.fixture_id, match)
    for season in (request.current_season, request.previous_season):
        for match in await source.completed_matches(league_id=request.league_id, season=season):
            matches.setdefault(match.fixture_id, match)
    return tuple(sorted(matches.values(), key=lambda match: (match.kickoff, match.fixture_id)))
