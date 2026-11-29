from pathlib import Path

import pytest

from bet_researcher.core.errors import ConfigurationError
from bet_researcher.domain.analyst_adjustment import AdjustmentFactor
from bet_researcher.domain.selections import Market, MatchPeriod
from bet_researcher.domain.team_news import NewsStatus
from bet_researcher.services import prompt_library
from bet_researcher.services.prompt_library import load_prompt

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "version",
    [
        "ticket_reader.v1",
        "ticket_reader.v2",
        "ticket_reader.v3",
        "selection_resolver.v1",
        "news_scout.v1",
        "news_scout.v2",
        "xg_analyst.v1",
        "xg_analyst.v2",
        "xg_analyst.v3",
        "xg_analyst.v4",
        "xg_analyst.v5",
    ],
)
def test_every_prompt_has_a_system_instruction_and_a_user_message(version: str) -> None:
    prompt = load_prompt(version)

    assert prompt.version == version
    assert prompt.system_instruction
    assert prompt.user_template.template
    assert "## User message" not in prompt.system_instruction


def test_values_are_inserted_as_plain_text() -> None:
    prompt = load_prompt("xg_analyst.v1")

    assert prompt.render(fact_sheet="Odds $5 and ${other}") == "Odds $5 and ${other}"


def test_a_missing_value_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="could not be filled"):
        load_prompt("news_scout.v1").render(home_team="Bayern")


def test_an_unknown_prompt_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="does not exist"):
        load_prompt("no_such_prompt.v9")


def test_a_prompt_without_both_sections_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "broken.v1.md").write_text("## System instruction\nOnly this.", encoding="utf-8")
    monkeypatch.setattr(prompt_library, "files", lambda _package: tmp_path)
    load_prompt.cache_clear()
    try:
        with pytest.raises(ConfigurationError, match="needs"):
            load_prompt("broken.v1")
    finally:
        load_prompt.cache_clear()


def test_the_ticket_reader_prompt_names_every_market() -> None:
    system = load_prompt("ticket_reader.v1").system_instruction

    assert [market for market in Market if market.value not in system] == []


def test_the_scout_prompt_names_every_news_status() -> None:
    system = load_prompt("news_scout.v1").system_instruction

    assert [status for status in NewsStatus if status.value not in system] == []


def test_the_analyst_prompt_names_every_factor() -> None:
    system = load_prompt("xg_analyst.v1").system_instruction

    assert [factor for factor in AdjustmentFactor if factor.value not in system] == []


def test_the_latest_analyst_summary_combines_distinct_reasons_for_both_teams() -> None:
    system = load_prompt("xg_analyst.v5").system_instruction

    assert "Cover both teams" in system
    assert "at least two distinct kinds of reliable evidence" in system
    assert "Do not repeat one point in different words" in system


def test_the_latest_analyst_accepts_free_text_predictions_without_inventing_odds() -> None:
    system = load_prompt("xg_analyst.v5").system_instruction

    assert "first half" in system
    assert "Do not calculate or invent a probability, fair odds" in system


def test_market_resolver_names_every_supported_market_and_period() -> None:
    system = load_prompt("selection_resolver.v1").system_instruction

    assert [market for market in Market if market.value not in system] == []
    assert [period for period in MatchPeriod if period.value not in system] == []
    assert "do not estimate a chance" in system
    assert "Never simplify or silently drop" in system
