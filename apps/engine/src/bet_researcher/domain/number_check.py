"""The number check from docs/method.md ("Who writes the sentences").

Gemini may join and reword the fact sheet's sentences, but it must not add numbers. Every
number in its text must match a number on the sheet it was given, at the precision written:
"2.8" or "about 3" is fine for a sheet value of 2.83; "2.85" is not.

Every run of digits counts, wherever it appears ("kane5", ".85", "v2.85"). The only exceptions
are the sheet's own ids (home.top3, N1): callers pass them as `ignored`, and their digits are
skipped on both sides. Numbers written as words, from zero to twenty, are checked too.

Known limits: larger numbers written as words ("thirty") are not checked, and rounding to a
whole number is lenient by design ("about 3" matches any sheet value from 2.5 to 3.49).
"""

import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

# A sign belongs to a number only when it is not acting as the separator in a date,
# scoreline or range (2026-11-28, 1-0). Unicode minus is normalised for Decimal.
_DIGITS = re.compile(r"(?<![\d.])(?:[+\-−])?(?:\d+(?:\.\d+)?|\.\d+)")
_WORDS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
)
_WORD_VALUES = {word: Decimal(value) for value, word in enumerate(_WORDS)}
_NUMBER_WORD = re.compile(r"\b(?:" + "|".join(_WORDS) + r")\b", re.IGNORECASE)


def extract_numbers(text: str, ignored: Iterable[str] = ()) -> tuple[Decimal, ...]:
    """Every signed number in the text, in order."""
    return tuple(value for _, value in _numbers(_without(text, ignored)))


def allowed_numbers(*sources: str, ignored: Iterable[str] = ()) -> frozenset[Decimal]:
    """The numbers Gemini may use: everything that appears in its source texts."""
    skip = tuple(ignored)
    return frozenset(number for source in sources for number in extract_numbers(source, skip))


def unsupported_numbers(
    text: str, allowed: Iterable[Decimal], ignored: Iterable[str] = ()
) -> tuple[str, ...]:
    """Numbers in `text` that match no allowed number, each reported once, in order."""
    allowed_values = frozenset(allowed)
    unsupported = [
        written
        for written, value in _numbers(_without(text, ignored))
        if not _is_supported(value, allowed_values)
    ]
    return tuple(dict.fromkeys(unsupported))


def _numbers(text: str) -> list[tuple[str, Decimal]]:
    """(as written, value) for every digit run and number word, in reading order."""
    found = [
        (m.start(), m.group(), Decimal(m.group().replace("−", "-"))) for m in _DIGITS.finditer(text)
    ]
    found += [
        (m.start(), m.group(), _WORD_VALUES[m.group().casefold()])
        for m in _NUMBER_WORD.finditer(text)
    ]
    return [(written, value) for _, written, value in sorted(found, key=lambda item: item[0])]


def _without(text: str, ignored: Iterable[str]) -> str:
    """Blank out whole-token ids so their digits are not read as numbers."""
    for token in sorted(set(ignored), key=len, reverse=True):
        pattern = rf"(?<![\w.]){re.escape(token)}(?!\w)"
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    return text


def _is_supported(written: Decimal, allowed: frozenset[Decimal]) -> bool:
    exponent = written.as_tuple().exponent
    if not isinstance(exponent, int):  # NaN or infinity; the patterns never produce these
        return False
    precision = Decimal(1).scaleb(exponent)
    return any(value.quantize(precision, rounding=ROUND_HALF_UP) == written for value in allowed)
