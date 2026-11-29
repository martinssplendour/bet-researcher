import pytest

from bet_researcher.domain.plain_text import is_plain_text

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "text",
    [
        "Bayern scored 1.6 a game in the 3 games Kane missed.",
        "Fewer than < a third of their goals came away from home.",
        "Kane (hamstring) is out; Olise is 50/50.",
        "Line one\nline two\twith a tab.",
    ],
)
def test_ordinary_sentences_are_plain_text(text: str) -> None:
    assert is_plain_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "Read more at https://example.com/kane",
        "See www.example.com for details",
        "[click here](http://example.com)",
        "[click here](example)",
        "javascript:alert(1)",
        "Kane is <b>out</b>",
        "<script>alert(1)</script>",
        "<!-- hidden -->",
        "Bell\x07 character",
    ],
)
def test_links_markup_and_control_characters_are_not_plain_text(text: str) -> None:
    assert not is_plain_text(text)
