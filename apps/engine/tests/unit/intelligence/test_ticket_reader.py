import asyncio
import json
from datetime import date
from typing import Any

import pytest

from bet_researcher.domain.selections import Market, MatchPeriod
from bet_researcher.integrations.gemini_types import GeminiError, GeminiReply
from bet_researcher.services.ticket_reader import (
    MAX_PICKS,
    InvalidTicketError,
    SlipImage,
    TicketText,
    TicketUnreadableError,
    image_type,
    read_ticket,
)

pytestmark = pytest.mark.unit

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 "


def pick(**overrides: Any) -> dict[str, Any]:
    return {
        "as_written": "Bayern v Mainz - Over 2.5 @ 1.45",
        "home_team": "Bayern",
        "away_team": "Mainz",
        "competition": "Bundesliga",
        "kickoff_date": "2026-11-28",
        "market": "total_over",
        "line": 2.5,
        "odds": 1.45,
        **overrides,
    }


def reply(*picks: dict[str, Any], total_odds: float | None = None) -> GeminiReply:
    return GeminiReply(
        text=json.dumps({"picks": list(picks), "total_odds": total_odds}),
        model_version="gemini-test-001",
    )


def test_text_tickets_are_read_into_free_text_predictions(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick(), total_odds=3.2))

    reading = asyncio.run(read_ticket(gemini, TicketText("Bayern v Mainz over 2.5 @1.45")))

    (read,) = reading.picks
    assert read.home_team == "Bayern"
    assert read.away_team == "Mainz"
    assert read.prediction == "Bayern v Mainz - Over 2.5 @ 1.45"
    assert read.market is Market.TOTAL_OVER
    assert read.period is MatchPeriod.FULL_TIME
    assert read.line == 2.5
    assert read.odds == 1.45
    assert read.competition == "Bundesliga"
    assert read.kickoff_date == date(2026, 11, 28)
    assert reading.unclear == ()
    assert reading.total_odds == 3.2
    assert reading.prompt_version == "ticket_reader.v3"
    assert reading.model_version == "gemini-test-001"


@pytest.mark.parametrize(
    ("text", "home", "away"),
    [
        ("real madrid vs alaves", "real madrid", "alaves"),
        ("Real Madrid V Alavés", "Real Madrid", "Alavés"),
        ("Real Madrid v. Alaves", "Real Madrid", "Alaves"),
        ("Real Madrid VS. Alaves", "Real Madrid", "Alaves"),
        ("Real Madrid versus Alaves", "Real Madrid", "Alaves"),
    ],
)
def test_plain_matchups_skip_ai_and_load_as_facts_only_games(
    fake_gemini: Any,
    text: str,
    home: str,
    away: str,
) -> None:
    gemini = fake_gemini()

    reading = asyncio.run(read_ticket(gemini, TicketText(text)))

    assert reading.picks == ()
    (matchup,) = reading.unclear
    assert matchup.home_team == home
    assert matchup.away_team == away
    assert "still run" in matchup.problem
    assert reading.model_version is None
    assert gemini.requests == []


def test_multiple_plain_matchups_skip_ai_and_preserve_order(fake_gemini: Any) -> None:
    gemini = fake_gemini()

    reading = asyncio.run(
        read_ticket(gemini, TicketText("Real Madrid vs Alaves\nChelsea v Arsenal"))
    )

    assert [(item.home_team, item.away_team) for item in reading.unclear] == [
        ("Real Madrid", "Alaves"),
        ("Chelsea", "Arsenal"),
    ]
    assert gemini.requests == []


def test_the_request_asks_for_json_and_puts_the_ticket_text_in_the_prompt(
    fake_gemini: Any,
) -> None:
    gemini = fake_gemini(reply(pick()))

    asyncio.run(read_ticket(gemini, TicketText("Bayern v Mainz over 2.5")))

    (request,) = gemini.requests
    assert "<slip>\nBayern v Mainz over 2.5\n</slip>" in request.prompt
    assert request.response_schema is not None
    assert request.images == ()
    assert request.search is None
    assert request.thinking_level == "low"
    assert request.include_thoughts is False


def test_screenshots_are_sent_as_images(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick()))

    asyncio.run(read_ticket(gemini, SlipImage(PNG, "image/png")))

    (request,) = gemini.requests
    assert request.images[0].data == PNG
    assert request.images[0].mime_type == "image/png"
    assert "attached image" in request.prompt


def test_correct_scores_and_handicaps_are_read(fake_gemini: Any) -> None:
    gemini = fake_gemini(
        reply(
            pick(market="correct_score", line=None, score_home=2, score_away=1),
            pick(market="home_handicap", line=-1.5),
            pick(market="home_win", line=None),
        )
    )

    reading = asyncio.run(read_ticket(gemini, TicketText("three picks")))

    assert [(p.market, p.line, p.score) for p in reading.picks] == [
        (Market.CORRECT_SCORE, None, (2, 1)),
        (Market.HOME_HANDICAP, -1.5, None),
        (Market.HOME_WIN, None, None),
    ]


def test_first_half_market_is_kept_as_a_structured_period_pick(fake_gemini: Any) -> None:
    gemini = fake_gemini(
        reply(
            pick(
                as_written="Bayern v Mainz first half over 0.5",
                market="total_over",
                period="first_half",
                line=0.5,
            )
        )
    )

    reading = asyncio.run(read_ticket(gemini, TicketText("first half over 0.5")))

    (read,) = reading.picks
    assert read.market is Market.TOTAL_OVER
    assert read.period is MatchPeriod.FIRST_HALF
    assert read.line == 0.5


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"odds": 1.0}, "odds"),
        ({"odds": 5000.0}, "odds"),
        ({"away_team": "bayern"}, "two teams"),
        ({"home_team": " "}, "two teams"),
        ({"home_team": "<b>Bayern</b>"}, "two teams"),
        ({"competition": "<script>bad</script>"}, "two teams"),
    ],
)
def test_picks_with_invalid_identity_or_odds_come_back_for_the_user_to_confirm(
    fake_gemini: Any, overrides: dict[str, Any], problem: str
) -> None:
    gemini = fake_gemini(reply(pick(**overrides)))

    reading = asyncio.run(read_ticket(gemini, TicketText("one pick")))

    assert reading.picks == ()
    (unclear,) = reading.unclear
    assert problem in unclear.problem
    assert unclear.as_written == "Bayern v Mainz - Over 2.5 @ 1.45"


@pytest.mark.parametrize("market", ["unsupported", "corners_over", "first_half_over"])
def test_unusual_markets_remain_researchable_as_free_text(fake_gemini: Any, market: str) -> None:
    gemini = fake_gemini(
        reply(pick(as_written="Bayern v Mainz first half over 0.5", market=market))
    )

    reading = asyncio.run(read_ticket(gemini, TicketText("one pick")))

    assert reading.unclear == ()
    assert reading.picks[0].prediction == "Bayern v Mainz first half over 0.5"


def test_a_missing_as_written_falls_back_to_the_teams(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick(as_written=" ", market="unsupported")))

    reading = asyncio.run(read_ticket(gemini, TicketText("one pick")))

    assert reading.picks[0].prediction == "Bayern v Mainz"


def test_unsafe_as_written_text_is_returned_for_confirmation(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick(as_written="javascript:alert(1)")))

    reading = asyncio.run(read_ticket(gemini, TicketText("one pick")))

    assert reading.picks == ()
    assert "two teams" in reading.unclear[0].problem


def test_unreadable_dates_and_blank_competitions_are_left_out(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick(kickoff_date="Saturday", competition=" ", odds=None)))

    (read,) = asyncio.run(read_ticket(gemini, TicketText("one pick"))).picks

    assert read.kickoff_date is None
    assert read.competition is None
    assert read.odds is None


def test_implausible_total_odds_are_ignored(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick(), total_odds=0.5))

    assert asyncio.run(read_ticket(gemini, TicketText("one pick"))).total_odds is None


@pytest.mark.parametrize(
    "answer",
    [
        GeminiError("Gemini could not be reached (ConnectError)."),
        GeminiReply(text="not json"),
        GeminiReply(text=json.dumps({"total_odds": 2.0})),
    ],
)
def test_failed_or_malformed_readings_ask_the_user_to_type_the_picks(
    fake_gemini: Any, answer: GeminiReply | GeminiError
) -> None:
    with pytest.raises(TicketUnreadableError, match="type the picks"):
        asyncio.run(read_ticket(fake_gemini(answer), TicketText("one pick")))


def test_a_slip_with_no_picks_is_unreadable(fake_gemini: Any) -> None:
    with pytest.raises(TicketUnreadableError, match="any picks"):
        asyncio.run(read_ticket(fake_gemini(reply()), TicketText("nothing")))


def test_a_slip_with_too_many_picks_is_refused(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(*[pick()] * (MAX_PICKS + 1)))

    with pytest.raises(TicketUnreadableError, match="at most"):
        asyncio.run(read_ticket(gemini, TicketText("many picks")))


@pytest.mark.parametrize("text", ["", "   ", "x" * 5_001])
def test_empty_or_oversized_text_is_refused(text: str) -> None:
    with pytest.raises(InvalidTicketError):
        TicketText(text)


@pytest.mark.parametrize(
    ("data", "mime_type"),
    [
        (b"", "image/png"),
        (b"GIF89a" + b"\x00" * 10, "image/gif"),
        (PNG, "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024), "image/png"),
    ],
)
def test_images_must_be_real_small_png_jpeg_or_webp(data: bytes, mime_type: str) -> None:
    with pytest.raises(InvalidTicketError):
        SlipImage(data, mime_type)


@pytest.mark.parametrize(
    ("data", "expected"),
    [(PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp"), (b"%PDF-1.7", None)],
)
def test_image_type_reads_the_file_signature(data: bytes, expected: str | None) -> None:
    assert image_type(data) == expected


def test_overlong_fields_make_the_reading_unusable(fake_gemini: Any) -> None:
    gemini = fake_gemini(reply(pick(as_written="x" * 301)))

    with pytest.raises(TicketUnreadableError):
        asyncio.run(read_ticket(gemini, TicketText("one pick")))
