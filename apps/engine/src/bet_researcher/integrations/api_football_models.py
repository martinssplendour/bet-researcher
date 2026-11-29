"""Validated API-Football response models used by the historical-data client."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from bet_researcher.domain.match_record import MatchRecord

FINISHED_FIXTURE_STATUSES = frozenset({"FT", "AET", "PEN", "AWD", "WO"})


class ApiFootballModel(BaseModel):
    """Provider data is immutable and ignores fields the engine does not consume."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class ApiPaging(ApiFootballModel):
    current: int = 1
    total: int = 1


class ApiEnvelope[ResponseT](ApiFootballModel):
    get: str
    parameters: dict[str, Any]
    errors: dict[str, Any] | list[Any]
    results: int
    paging: ApiPaging
    response: tuple[ResponseT, ...]


class ApiTeam(ApiFootballModel):
    id: int
    name: str
    code: str | None = None
    country: str | None = None
    national: bool | None = None


class ApiTeamSearchResult(ApiFootballModel):
    team: ApiTeam


class ApiFixtureStatus(ApiFootballModel):
    short: str


class ApiFixtureIdentity(ApiFootballModel):
    id: int
    date: datetime
    status: ApiFixtureStatus


class ApiLeague(ApiFootballModel):
    id: int
    season: int
    name: str | None = None


class ApiFixtureTeams(ApiFootballModel):
    home: ApiTeam
    away: ApiTeam


class ApiGoals(ApiFootballModel):
    home: int | None
    away: int | None


class ApiEventTime(ApiFootballModel):
    elapsed: int
    extra: int | None = None


class ApiEventPerson(ApiFootballModel):
    id: int | None = None
    name: str | None = None


class ApiFixtureEvent(ApiFootballModel):
    """One provider event embedded in a completed fixture response."""

    time: ApiEventTime
    team: ApiTeam
    player: ApiEventPerson | None = None
    assist: ApiEventPerson | None = None
    type: str
    detail: str
    comments: str | None = None


class ApiFixture(ApiFootballModel):
    fixture: ApiFixtureIdentity
    league: ApiLeague
    teams: ApiFixtureTeams
    goals: ApiGoals
    events: tuple[ApiFixtureEvent, ...] = ()

    def to_match_record(self) -> MatchRecord | None:
        """Convert a finished fixture; upcoming and abandoned fixtures are not history."""
        if self.fixture.status.short not in FINISHED_FIXTURE_STATUSES:
            return None
        if self.goals.home is None or self.goals.away is None:
            return None
        return MatchRecord(
            fixture_id=self.fixture.id,
            kickoff=self.fixture.date,
            season=self.league.season,
            competition_id=self.league.id,
            home_team_id=self.teams.home.id,
            away_team_id=self.teams.away.id,
            home_goals=self.goals.home,
            away_goals=self.goals.away,
        )


class ApiCoach(ApiFootballModel):
    id: int | None = None
    name: str


class ApiLineupPlayer(ApiFootballModel):
    id: int
    name: str
    number: int | None = None
    position: str | None = Field(default=None, alias="pos")
    grid: str | None = None


class ApiLineupSlot(ApiFootballModel):
    player: ApiLineupPlayer


class ApiLineup(ApiFootballModel):
    team: ApiTeam
    formation: str | None = None
    coach: ApiCoach
    starting_xi: tuple[ApiLineupSlot, ...] = Field(alias="startXI")
    substitutes: tuple[ApiLineupSlot, ...]


class ApiPlayer(ApiFootballModel):
    id: int
    name: str


class ApiGameStatistics(ApiFootballModel):
    appearances: int | None = Field(default=None, alias="appearences")
    lineups: int | None = None
    minutes: int | None = None
    number: int | None = None
    position: str | None = None
    rating: str | None = None
    captain: bool | None = None
    substitute: bool | None = None


class ApiGoalStatistics(ApiFootballModel):
    total: int | None = None
    assists: int | None = None


class ApiPlayerStatisticLine(ApiFootballModel):
    games: ApiGameStatistics
    goals: ApiGoalStatistics


class ApiPlayerStatistics(ApiFootballModel):
    player: ApiPlayer
    statistics: tuple[ApiPlayerStatisticLine, ...]


class ApiFixturePlayers(ApiFootballModel):
    team: ApiTeam
    players: tuple[ApiPlayerStatistics, ...]


class ApiInjuredPlayer(ApiPlayer):
    type: str
    reason: str | None = None


class ApiFixtureReference(ApiFootballModel):
    id: int


class ApiInjury(ApiFootballModel):
    player: ApiInjuredPlayer
    team: ApiTeam
    fixture: ApiFixtureReference
    league: ApiLeague
