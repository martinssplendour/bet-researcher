from datetime import date

import pytest

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.team_news import (
    DropReason,
    NewsFinding,
    NewsSide,
    NewsSource,
    NewsStatus,
    OfficialAbsence,
    OfficialConflict,
    OfficialStatus,
    check_findings,
    same_player,
)

pytestmark = pytest.mark.unit

AS_OF = date(2026, 11, 27)
SOURCE = NewsSource(
    uri="https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc",
    title="kicker.de",
    domain="kicker.de",
)
OFFICIAL = (OfficialAbsence(side=NewsSide.HOME, player="H. Kane", status=OfficialStatus.OUT),)


def finding(
    *,
    subject: str = "Harry Kane",
    status: NewsStatus = NewsStatus.OUT,
    side: NewsSide = NewsSide.HOME,
    published_on: date = date(2026, 11, 26),
    sources: tuple[NewsSource, ...] = (SOURCE,),
) -> NewsFinding:
    return NewsFinding(
        side=side,
        subject=subject,
        status=status,
        is_confirmed=True,
        published_on=published_on,
        claim=f"{subject}: {status}.",
        sources=sources,
    )


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Harry Kane", "H. Kane"),
        ("Kane", "Harry Kane"),
        ("Luis Díaz", "Luis Diaz"),
        ("Thomas Müller", "Muller"),
        ("Trent Alexander-Arnold", "T. Alexander-Arnold"),
        ("Trent Alexander-Arnold", "Alexander-Arnold"),
        ("Kevin De Bruyne", "De Bruyne"),
        ("Vinicius Junior", "Vinicius Jr"),
        ("Martin Ødegaard", "Odegaard"),
        ("Son Heung-min", "Heung-min Son"),
        ("Junior", "junior"),
    ],
)
def test_same_player_matches_common_spellings(first: str, second: str) -> None:
    assert same_player(first, second)


@pytest.mark.parametrize(
    ("first", "second"),
    [("Harry Kane", "Martin Kane"), ("Harry Kane", "Harry Winks"), ("", "Kane")],
)
def test_same_player_rejects_different_players(first: str, second: str) -> None:
    assert not same_player(first, second)


def test_findings_are_kept_with_ids_in_order() -> None:
    check = check_findings(
        (finding(), finding(subject="Michael Olise", status=NewsStatus.DOUBTFUL)), OFFICIAL, AS_OF
    )

    assert [kept.finding_id for kept in check.kept] == ["N1", "N2"]
    assert check.dropped == ()


def test_a_finding_without_a_google_source_is_dropped() -> None:
    check = check_findings((finding(sources=()),), OFFICIAL, AS_OF)

    assert check.kept == ()
    assert check.dropped[0].reason is DropReason.NO_SOURCE


def test_findings_older_than_seven_days_are_dropped() -> None:
    old = finding(published_on=date(2026, 11, 19))
    edge = finding(published_on=date(2026, 11, 20))

    check = check_findings((old, edge), OFFICIAL, AS_OF)

    assert [kept.finding for kept in check.kept] == [edge]
    assert check.dropped[0].reason is DropReason.TOO_OLD


def test_dates_in_the_future_beyond_one_day_of_time_zone_slack_are_dropped() -> None:
    tomorrow = finding(published_on=date(2026, 11, 28))
    later = finding(published_on=date(2026, 11, 29))

    check = check_findings((tomorrow, later), OFFICIAL, AS_OF)

    assert [kept.finding for kept in check.kept] == [tomorrow]
    assert check.dropped[0].reason is DropReason.FUTURE_DATE


def test_news_that_a_listed_player_is_fit_contradicts_the_official_list() -> None:
    check = check_findings((finding(status=NewsStatus.FIT),), OFFICIAL, AS_OF)

    assert check.kept[0].conflict is OfficialConflict.CONTRADICTS_OFFICIAL_LIST


def test_a_different_absence_status_contradicts_the_official_list() -> None:
    check = check_findings((finding(status=NewsStatus.DOUBTFUL),), OFFICIAL, AS_OF)

    assert check.kept[0].conflict is OfficialConflict.CONTRADICTS_OFFICIAL_LIST


def test_news_that_agrees_with_the_official_list_raises_no_flag() -> None:
    check = check_findings((finding(), finding(status=NewsStatus.LIKELY_RESTED)), OFFICIAL, AS_OF)

    assert [kept.conflict for kept in check.kept] == [None, None]


def test_an_ambiguous_shared_surname_is_not_attached_to_the_first_player() -> None:
    official = (
        OfficialAbsence(NewsSide.HOME, "Bernardo Silva", OfficialStatus.OUT),
        OfficialAbsence(NewsSide.HOME, "Thiago Silva", OfficialStatus.OUT),
    )

    check = check_findings((finding(subject="Silva", status=NewsStatus.FIT),), official, AS_OF)

    assert check.kept[0].conflict is None


def test_an_absence_missing_from_the_official_list_is_flagged() -> None:
    check = check_findings(
        (finding(subject="Michael Olise", status=NewsStatus.LIKELY_RESTED),), OFFICIAL, AS_OF
    )

    assert check.kept[0].conflict is OfficialConflict.NOT_ON_OFFICIAL_LIST


@pytest.mark.parametrize(
    "item",
    [
        finding(subject="Martin Kane", side=NewsSide.AWAY, status=NewsStatus.FIT),
        finding(subject="manager", side=NewsSide.MATCH, status=NewsStatus.OTHER),
        finding(subject="travel", status=NewsStatus.OTHER),
        finding(subject="Michael Olise", status=NewsStatus.FIT),
    ],
)
def test_findings_that_say_nothing_about_listed_absences_raise_no_flag(item: NewsFinding) -> None:
    assert check_findings((item,), OFFICIAL, AS_OF).kept[0].conflict is None


@pytest.mark.parametrize(("subject", "claim"), [("  ", "Out."), ("Harry Kane", " ")])
def test_a_finding_needs_a_subject_and_a_claim(subject: str, claim: str) -> None:
    with pytest.raises(DomainError):
        NewsFinding(
            side=NewsSide.HOME,
            subject=subject,
            status=NewsStatus.OUT,
            is_confirmed=False,
            published_on=AS_OF,
            claim=claim,
            sources=(SOURCE,),
        )


def test_the_official_list_belongs_to_a_team_not_the_match() -> None:
    with pytest.raises(DomainError):
        OfficialAbsence(side=NewsSide.MATCH, player="H. Kane", status=OfficialStatus.OUT)


def test_an_official_absence_needs_a_player_name() -> None:
    with pytest.raises(DomainError):
        OfficialAbsence(side=NewsSide.HOME, player=" ", status=OfficialStatus.OUT)
