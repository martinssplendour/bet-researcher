"""Validated API-Football models used by pre-match research."""

from datetime import datetime
from typing import Any

from pydantic import Field

from bet_researcher.integrations.api_football_models import (
    ApiFootballModel,
    ApiLeague,
    ApiPaging,
    ApiTeam,
)


class ApiObjectEnvelope[ResponseT](ApiFootballModel):
    """API-Football envelope for endpoints whose response is one object."""

    get: str
    parameters: dict[str, Any] | list[Any]
    errors: dict[str, Any] | list[Any]
    results: int
    paging: ApiPaging | None = None
    response: ResponseT


class ApiStandingEntry(ApiFootballModel):
    rank: int
    team: ApiTeam
    points: int
    goals_difference: int = Field(alias="goalsDiff")
    group: str
    form: str | None = None
    status: str | None = None
    description: str | None = None


class ApiStandingsLeague(ApiLeague):
    standings: tuple[tuple[ApiStandingEntry, ...], ...]


class ApiStandings(ApiFootballModel):
    league: ApiStandingsLeague


class ApiSplitCount(ApiFootballModel):
    home: int | None = None
    away: int | None = None
    total: int | None = None


class ApiFixtureSummary(ApiFootballModel):
    played: ApiSplitCount
    wins: ApiSplitCount
    draws: ApiSplitCount
    loses: ApiSplitCount


class ApiGoalAverage(ApiFootballModel):
    home: str | None = None
    away: str | None = None
    total: str | None = None


class ApiGoalSummary(ApiFootballModel):
    total: ApiSplitCount
    average: ApiGoalAverage


class ApiGoalsForAgainst(ApiFootballModel):
    for_: ApiGoalSummary = Field(alias="for")
    against: ApiGoalSummary


class ApiTeamStatistics(ApiFootballModel):
    league: ApiLeague
    team: ApiTeam
    form: str | None = None
    fixtures: ApiFixtureSummary
    goals: ApiGoalsForAgainst


class ApiOddValue(ApiFootballModel):
    value: str
    odd: str


class ApiBetMarket(ApiFootballModel):
    id: int
    name: str
    values: tuple[ApiOddValue, ...]


class ApiBookmaker(ApiFootballModel):
    id: int
    name: str
    bets: tuple[ApiBetMarket, ...]


class ApiOddsFixture(ApiFootballModel):
    id: int
    date: datetime


class ApiFixtureOdds(ApiFootballModel):
    league: ApiLeague
    fixture: ApiOddsFixture
    update: datetime
    bookmakers: tuple[ApiBookmaker, ...]


class ApiAccount(ApiFootballModel):
    firstname: str
    lastname: str
    email: str


class ApiSubscription(ApiFootballModel):
    plan: str
    active: bool


class ApiRequestUsage(ApiFootballModel):
    current: int
    limit_day: int


class ApiStatus(ApiFootballModel):
    account: ApiAccount
    subscription: ApiSubscription
    requests: ApiRequestUsage
