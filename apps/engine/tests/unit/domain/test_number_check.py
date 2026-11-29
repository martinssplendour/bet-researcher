from decimal import Decimal

import pytest

from bet_researcher.domain.number_check import (
    allowed_numbers,
    extract_numbers,
    unsupported_numbers,
)

pytestmark = pytest.mark.unit

FACT_SHEET = (
    "Form, last 5   2.2 scored / 0.8 conceded per game (window 2.83 / 0.9) -> attack -21%\n"
    "Missing  Kane OUT 41% of goals · Olise DOUBT 19%\n"
    "Without Kane  1.6 goals/game in 3 games (2.9 with him)\n"
    "Suggested adj.  x0.83 · Motivation 1st, +4 pts, 22 games left · kickoff 2026-11-28 15:30\n"
    "[N1] Kane will miss the next two weeks"
)


def test_extract_numbers_reads_integers_decimals_and_percentages() -> None:
    # Gemini writes typographic minus and multiplication signs; the sign is evidence too.
    assert extract_numbers("2.2 scored, attack \u221221%, 11 in 12, ×0.83") == (
        Decimal("2.2"),
        Decimal("-21"),
        Decimal("11"),
        Decimal("12"),
        Decimal("0.83"),
    )


def test_a_negative_fact_cannot_be_reworded_as_a_positive_change() -> None:
    allowed = allowed_numbers("Attack change \u221221%")

    assert unsupported_numbers("Attack improved +21%", allowed) == ("+21",)


def test_extract_numbers_finds_digits_glued_to_letters_or_dots() -> None:
    assert extract_numbers("scored .85 goals, kane5 and v2.85") == (
        Decimal("0.85"),
        Decimal("5"),
        Decimal("2.85"),
    )


def test_ids_passed_as_ignored_are_skipped_whole() -> None:
    text = "see [N1], n1 and home.top3, but not N12"

    assert extract_numbers(text, ignored=("N1", "home.top3")) == (Decimal("12"),)


def test_extract_numbers_splits_dates_times_and_scorelines() -> None:
    assert extract_numbers("2026-11-28 at 15:30, last met 1-0") == tuple(
        Decimal(n) for n in ("2026", "11", "28", "15", "30", "1", "0")
    )


def test_numbers_written_as_words_are_read() -> None:
    assert extract_numbers("Three games, then twenty minutes") == (Decimal(3), Decimal(20))


def test_text_using_only_fact_sheet_numbers_is_supported() -> None:
    text = "Bayern scored 1.6 a game in the three games Kane missed; he scores 41% of their goals."

    assert unsupported_numbers(text, allowed_numbers(FACT_SHEET)) == ()


def test_rounded_versions_of_fact_sheet_numbers_are_supported() -> None:
    # 2.83 -> "2.8"; 2.9 -> "about 3"; 0.83 -> "0.830" is the same value at more precision.
    text = "They average 2.8 a game, about 3 at home, and the multiplier is 0.830."

    assert unsupported_numbers(text, allowed_numbers(FACT_SHEET)) == ()


def test_invented_numbers_are_reported_once_in_order() -> None:
    text = "Kane has 17 goals and Bayern win 65% of games; again 17 goals, seventeen in all."

    assert unsupported_numbers(text, allowed_numbers(FACT_SHEET)) == ("17", "65", "seventeen")


def test_numbers_hidden_in_words_or_after_dots_are_caught() -> None:
    assert unsupported_numbers("kane7 scored .85 a game", allowed_numbers(FACT_SHEET)) == (
        "7",
        ".85",
    )


def test_precision_matters_a_more_precise_number_must_match_exactly() -> None:
    # The sheet says 2.2; "2.25" claims precision the sheet does not have.
    assert unsupported_numbers("2.25 a game", allowed_numbers(FACT_SHEET)) == ("2.25",)


def test_allowed_numbers_combines_several_sources_and_skips_ids() -> None:
    allowed = allowed_numbers("[N7] 1.6 goals", "x0.92", ignored=("N7",))

    assert allowed == frozenset({Decimal("1.6"), Decimal("0.92")})


def test_text_without_numbers_is_always_supported() -> None:
    assert unsupported_numbers("Kane is out and Olise is a doubt.", frozenset()) == ()
