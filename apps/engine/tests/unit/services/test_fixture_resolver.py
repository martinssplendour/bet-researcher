import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from bet_researcher.core.errors import IntegrationError
from bet_researcher.integrations.api_football_models import ApiFixture, ApiTeam
from bet_researcher.services.fixture_resolver import (
    FixtureResolutionRequest,
    FixtureResolver,
    TeamPairCandidates,
    TeamPairSelection,
    rank_team_candidates,
    resolve_fixture,
    team_name_similarity,
    team_names_match,
    team_search_queries,
)

pytestmark = pytest.mark.unit


def _fixture(
    fixture_id: int,
    home: str,
    away: str,
    kickoff: datetime,
    *,
    home_id: int | None = None,
    away_id: int | None = None,
) -> ApiFixture:
    return ApiFixture.model_validate(
        {
            "fixture": {
                "id": fixture_id,
                "date": kickoff.isoformat(),
                "status": {"short": "NS"},
            },
            "league": {"id": 39, "name": "Test League", "season": 2026},
            "teams": {
                "home": {"id": home_id or fixture_id * 2, "name": home},
                "away": {"id": away_id or fixture_id * 2 + 1, "name": away},
            },
            "goals": {"home": None, "away": None},
        }
    )


def _request(
    home: str,
    away: str,
    kickoff: datetime | None = None,
    fixture_id: int | None = None,
) -> FixtureResolutionRequest:
    return FixtureResolutionRequest(home, away, kickoff, fixture_id)


def test_resolves_ticket_with_one_call_per_date_and_preserves_order() -> None:
    first_kickoff = datetime(2026, 12, 1, 15, tzinfo=UTC)
    second_kickoff = datetime(2026, 12, 2, 20, tzinfo=UTC)
    fixtures = {
        first_kickoff.date(): (
            _fixture(1, "Arsenal FC", "Chelsea", first_kickoff),
            _fixture(2, "Liverpool", "Everton", first_kickoff),
        ),
        second_kickoff.date(): (_fixture(3, "Real Madrid", "Sevilla", second_kickoff),),
    }

    class Source:
        def __init__(self) -> None:
            self.calls: list[date] = []

        async def fixtures_on_date(self, match_date: date) -> tuple[ApiFixture, ...]:
            self.calls.append(match_date)
            return fixtures[match_date]

    source = Source()
    requests = (
        _request("Liverpool", "Everton", first_kickoff),
        _request("Real Madrid", "Sevilla", second_kickoff),
        _request("Arsenal", "Chelsea FC", first_kickoff),
    )

    resolved = asyncio.run(FixtureResolver(source).resolve_many(requests))

    assert [fixture.fixture.id for fixture in resolved] == [2, 3, 1]
    assert source.calls == [first_kickoff.date(), second_kickoff.date()]


def test_undated_ticket_resolves_team_then_selects_next_fixture() -> None:
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    first = _fixture(11, "Arsenal FC", "Chelsea", now + timedelta(days=2))
    later = _fixture(12, "Arsenal", "Chelsea FC", now + timedelta(days=9))
    other = _fixture(13, "Liverpool", "Everton", now + timedelta(days=1))

    class Source:
        def __init__(self) -> None:
            self.searches: list[str] = []
            self.team_ids: list[int] = []

        async def search_teams(self, query: str) -> tuple[ApiTeam, ...]:
            self.searches.append(query)
            return (ApiTeam(id=42, name="Arsenal FC"),)

        async def upcoming_fixtures(
            self, team_id: int, *, count: int = 50
        ) -> tuple[ApiFixture, ...]:
            assert count == 50
            self.team_ids.append(team_id)
            return (other, later, first)

    source = Source()
    requests = (_request("Arsenal", "Chelsea"),)

    resolved = asyncio.run(
        FixtureResolver(source, clock=lambda: now).resolve_many(requests)  # type: ignore[arg-type]
    )

    assert [fixture.fixture.id for fixture in resolved] == [11]
    assert source.searches == ["Arsenal"]
    assert source.team_ids == [42]


def test_undated_lookup_broadens_a_typo_search_by_prefix() -> None:
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    target = _fixture(21, "Manchester United", "Chelsea", now + timedelta(days=20))

    class Source:
        def __init__(self) -> None:
            self.searches: list[str] = []

        async def search_teams(self, query: str) -> tuple[ApiTeam, ...]:
            self.searches.append(query)
            if query == "manc":
                return (ApiTeam(id=33, name="Manchester United"),)
            return ()

        async def upcoming_fixtures(
            self, team_id: int, *, count: int = 50
        ) -> tuple[ApiFixture, ...]:
            assert team_id == 33
            assert count == 50
            return (target,)

    source = Source()
    resolved = asyncio.run(
        FixtureResolver(source, clock=lambda: now).resolve_many(
            (_request("Manchster Unted", "Chelsea"),)
        )  # type: ignore[arg-type]
    )

    assert resolved[0].fixture.id == 21
    assert source.searches == ["Manchster Unted", "manchster", "manc"]


def test_ai_resolves_multiple_alias_gaps_in_one_batch_then_fixture_ids_verify_them() -> None:
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    leeds_fixture = _fixture(
        1557483,
        "Leeds",
        "Coventry",
        now + timedelta(hours=3),
        home_id=63,
        away_id=137,
    )
    malaga_fixture = _fixture(
        1570469,
        "Malaga",
        "Athletic Club",
        now + timedelta(hours=3, minutes=15),
        home_id=140,
        away_id=531,
    )

    class Source:
        async def search_teams(self, query: str) -> tuple[ApiTeam, ...]:
            if query == "Leeds United":
                return (
                    ApiTeam(id=9001, name="Leeds United U21", country="England"),
                    ApiTeam(id=63, name="Leeds", country="England"),
                )
            if query == "Coventry City":
                return (ApiTeam(id=137, name="Coventry", country="England"),)
            if query == "Malaga CF":
                return (ApiTeam(id=140, name="Malaga", country="Spain"),)
            if query == "Athletic Bilbao":
                return (ApiTeam(id=531, name="Athletic Club", country="Spain"),)
            return ()

        async def upcoming_fixtures(
            self, team_id: int, *, count: int = 50
        ) -> tuple[ApiFixture, ...]:
            assert count == 50
            if team_id == 63:
                return (leeds_fixture,)
            if team_id == 140:
                return (malaga_fixture,)
            return ()

    class Resolver:
        def __init__(self) -> None:
            self.calls: list[tuple[TeamPairCandidates, ...]] = []

        async def resolve_many(
            self, requests: tuple[TeamPairCandidates, ...]
        ) -> dict[int, TeamPairSelection]:
            self.calls.append(requests)
            by_home = {request.home_team: request for request in requests}
            return {
                by_home["Leeds United"].request_id: TeamPairSelection(63, 137, "high"),
                by_home["Malaga CF"].request_id: TeamPairSelection(140, 531, "high"),
            }

    resolver = Resolver()
    resolved = asyncio.run(
        FixtureResolver(Source(), clock=lambda: now, team_resolver=resolver).resolve_many(  # type: ignore[arg-type]
            (
                _request("Leeds United", "Coventry City"),
                _request("Malaga CF", "Athletic Bilbao"),
            )
        )
    )

    assert [fixture.fixture.id for fixture in resolved] == [1557483, 1570469]
    assert len(resolver.calls) == 1
    assert len(resolver.calls[0]) == 2
    leeds = next(item for item in resolver.calls[0] if item.home_team == "Leeds United")
    assert leeds.home_candidates[0].id == 63


def test_dated_alias_failure_uses_ai_only_with_real_fixture_pairs() -> None:
    kickoff = datetime(2026, 11, 28, 15, tzinfo=UTC)
    target = _fixture(1557483, "Leeds", "Coventry", kickoff, home_id=63, away_id=137)

    class Source:
        async def fixtures_on_date(self, match_date: date) -> tuple[ApiFixture, ...]:
            assert match_date == kickoff.date()
            return (target,)

    class Resolver:
        async def resolve_many(
            self, requests: tuple[TeamPairCandidates, ...]
        ) -> dict[int, TeamPairSelection]:
            assert requests[0].valid_pairs == ((63, 137),)
            return {requests[0].request_id: TeamPairSelection(63, 137, "high")}

    resolved = asyncio.run(
        FixtureResolver(Source(), team_resolver=Resolver()).resolve_many(  # type: ignore[arg-type]
            (_request("Leeds United", "Coventry City", kickoff),)
        )
    )

    assert resolved[0].fixture.id == 1557483


def test_senior_team_ranks_ahead_of_youth_team_for_unmarked_request() -> None:
    ranked = rank_team_candidates(
        "Leeds United",
        (
            ApiTeam(id=1, name="Leeds United U21"),
            ApiTeam(id=2, name="Leeds"),
        ),
    )

    assert [team.id for team in ranked] == [2, 1]


def test_team_search_broadens_when_full_name_returns_only_youth_sides() -> None:
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    target = _fixture(
        1557483,
        "Leeds",
        "Coventry",
        now + timedelta(hours=3),
        home_id=63,
        away_id=137,
    )

    class Source:
        def __init__(self) -> None:
            self.searches: list[str] = []

        async def search_teams(self, query: str) -> tuple[ApiTeam, ...]:
            self.searches.append(query)
            if query == "Leeds United":
                return (ApiTeam(id=14430, name="Leeds United U21"),)
            if query == "leeds":
                return (ApiTeam(id=63, name="Leeds"),)
            if query == "Coventry City":
                return (ApiTeam(id=15645, name="Coventry City U23"),)
            if query == "coventry":
                return (ApiTeam(id=137, name="Coventry"),)
            return ()

        async def upcoming_fixtures(
            self, team_id: int, *, count: int = 50
        ) -> tuple[ApiFixture, ...]:
            assert count == 50
            return (target,) if team_id == 63 else ()

    class Resolver:
        async def resolve_many(
            self, requests: tuple[TeamPairCandidates, ...]
        ) -> dict[int, TeamPairSelection]:
            return {requests[0].request_id: TeamPairSelection(63, 137, "high")}

    source = Source()
    resolved = asyncio.run(
        FixtureResolver(source, clock=lambda: now, team_resolver=Resolver()).resolve_many(  # type: ignore[arg-type]
            (_request("Leeds United", "Coventry City"),)
        )
    )

    assert resolved[0].fixture.id == 1557483
    assert source.searches == ["Leeds United", "leeds", "Coventry City", "coventry"]


@pytest.mark.parametrize(
    ("ticket_name", "provider_name"),
    [
        ("Paderborn", "SC Paderborn 07"),
        ("Schalke", "FC Schalke 04"),
        ("Bayern Munich", "Bayern M\u00fcnchen"),
        ("Cologne", "1. FC K\u00f6ln"),
        ("SV 07 Elversberg", "SV Elversberg"),
        ("Manchster Unted", "Manchester United"),
        ("Man U", "Manchester United"),
        ("Man Utd", "Manchester United"),
    ],
)
def test_matches_aliases_numbers_accents_and_minor_typos(
    ticket_name: str, provider_name: str
) -> None:
    assert team_names_match(ticket_name, provider_name)


def test_unrelated_teams_do_not_pass_the_similarity_threshold() -> None:
    assert team_name_similarity("Manchester City", "Leicester City") < 0.78


def test_common_nickname_searches_the_provider_canonical_name_first() -> None:
    assert team_search_queries("man u")[:2] == ("manchester united", "man u")


def test_kickoff_proximity_breaks_a_name_similarity_tie() -> None:
    kickoff = datetime(2026, 12, 1, 20, tzinfo=UTC)
    fixtures = (
        _fixture(1, "Arsenal", "Chelsea", kickoff - timedelta(hours=5)),
        _fixture(2, "Arsenal", "Chelsea", kickoff),
    )

    resolved = resolve_fixture(_request("Arsenal", "Chelsea", kickoff), fixtures)

    assert resolved.fixture.id == 2


def test_exact_fixture_id_is_authoritative_when_names_are_noisy() -> None:
    kickoff = datetime(2026, 12, 1, 20, tzinfo=UTC)
    fixtures = (_fixture(123, "1. FC K\u00f6ln", "SV Elversberg", kickoff),)

    resolved = resolve_fixture(
        _request("Unreadable home", "Unreadable away", kickoff, fixture_id=123),
        fixtures,
    )

    assert resolved.fixture.id == 123


def test_rejects_an_ambiguous_similarity_match() -> None:
    kickoff = datetime(2026, 12, 1, 20, tzinfo=UTC)
    fixtures = (
        _fixture(1, "Arsenal", "Chelsea", kickoff),
        _fixture(2, "Arsenal FC", "Chelsea FC", kickoff),
    )

    with pytest.raises(IntegrationError, match="More than one fixture resembles"):
        resolve_fixture(_request("Arsenal", "Chelsea", kickoff), fixtures)


def test_rejects_low_similarity_candidates() -> None:
    kickoff = datetime(2026, 12, 1, 20, tzinfo=UTC)
    fixtures = (_fixture(1, "Liverpool", "Everton", kickoff),)

    with pytest.raises(IntegrationError, match="Could not resolve Arsenal v Chelsea"):
        resolve_fixture(_request("Arsenal", "Chelsea", kickoff), fixtures)
