"""Step 39 of docs/method.md: code checks the news scout's findings.

- Every finding must carry at least one source from Google's own search results. Links are
  never taken from Gemini's text, so no made-up link can get through.
- Findings older than 7 days, or dated in the future, are dropped.
- News that contradicts the official injury list, or reports an absence the list doesn't
  have, is flagged as "things people might miss", never applied silently.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from bet_researcher.core.errors import DomainError

NEWS_MAX_AGE_DAYS = 7  # (tunable)
# News can carry tomorrow's date when it was published in a later time zone.
NEWS_DATE_SLACK_DAYS = 1


class NewsSide(StrEnum):
    """Who a finding is about."""

    HOME = "home"
    AWAY = "away"
    MATCH = "match"


class NewsStatus(StrEnum):
    """A finding's status for its player or topic (step 38)."""

    OUT = "out"
    DOUBTFUL = "doubtful"
    FIT = "fit"
    RETURNING = "returning"
    LIKELY_RESTED = "likely_rested"
    OTHER = "other"


class OfficialStatus(StrEnum):
    """Statuses on the official injury and suspension list (step 26)."""

    OUT = "out"
    DOUBTFUL = "doubtful"


class OfficialConflict(StrEnum):
    """Why a finding is something people might miss."""

    CONTRADICTS_OFFICIAL_LIST = "contradicts_official_list"
    NOT_ON_OFFICIAL_LIST = "not_on_official_list"


class DropReason(StrEnum):
    """Why a finding was not passed to the analyst."""

    NO_SOURCE = "no_source"
    TOO_OLD = "too_old"
    FUTURE_DATE = "future_date"


_ABSENCES = frozenset({NewsStatus.OUT, NewsStatus.DOUBTFUL, NewsStatus.LIKELY_RESTED})
_AVAILABLE = frozenset({NewsStatus.FIT, NewsStatus.RETURNING})
# Letters that Unicode does not decompose into a base letter plus an accent.
_TRANSLITERATION = str.maketrans(
    {"ø": "o", "ł": "l", "đ": "d", "æ": "ae", "œ": "oe", "þ": "th", "ı": "i"}
)
_NAME_SUFFIXES = frozenset({"jr", "junior", "sr", "senior", "ii", "iii"})


@dataclass(frozen=True, slots=True)
class NewsSource:
    """A web result Google returned for the search. `uri` is Google's link to the page."""

    uri: str
    title: str
    domain: str | None = None


@dataclass(frozen=True, slots=True)
class NewsFinding:
    """One piece of team news, as reported by the scout."""

    side: NewsSide
    subject: str
    status: NewsStatus
    is_confirmed: bool
    published_on: date
    claim: str
    sources: tuple[NewsSource, ...]

    def __post_init__(self) -> None:
        if not self.subject.strip() or not self.claim.strip():
            raise DomainError("A news finding needs a subject and a claim.")


@dataclass(frozen=True, slots=True)
class OfficialAbsence:
    """One entry on the official injury and suspension list for this match."""

    side: NewsSide
    player: str
    status: OfficialStatus

    def __post_init__(self) -> None:
        if self.side is NewsSide.MATCH:
            raise DomainError("An official absence belongs to the home or the away team.")
        if not self.player.strip():
            raise DomainError("An official absence needs a player name.")


@dataclass(frozen=True, slots=True)
class CheckedFinding:
    """A finding that passed the checks, with its id for the analyst's evidence links."""

    finding_id: str
    finding: NewsFinding
    conflict: OfficialConflict | None


@dataclass(frozen=True, slots=True)
class DroppedFinding:
    finding: NewsFinding
    reason: DropReason


@dataclass(frozen=True, slots=True)
class NewsCheck:
    """Every finding, kept or dropped, so all of them can be shown with the analysis."""

    kept: tuple[CheckedFinding, ...]
    dropped: tuple[DroppedFinding, ...]


def check_findings(
    findings: Iterable[NewsFinding],
    official: Iterable[OfficialAbsence],
    as_of: date,
    max_age_days: int = NEWS_MAX_AGE_DAYS,
) -> NewsCheck:
    """Apply step 39: drop unsourced or stale findings, flag conflicts with the official list."""
    official_list = tuple(official)
    kept: list[CheckedFinding] = []
    dropped: list[DroppedFinding] = []
    for item in findings:
        reason = _drop_reason(item, as_of, max_age_days)
        if reason is not None:
            dropped.append(DroppedFinding(item, reason))
            continue
        kept.append(CheckedFinding(f"N{len(kept) + 1}", item, _conflict(item, official_list)))
    return NewsCheck(kept=tuple(kept), dropped=tuple(dropped))


def same_player(first: str, second: str) -> bool:
    """Whether two spellings name the same player.

    Matches an initial ("H. Kane" and "Harry Kane"), a surname alone ("Kane", "De Bruyne",
    "Alexander-Arnold"), reordered names ("Son Heung-min"), special letters ("Ødegaard") and
    suffixes ("Vinicius Jr").
    """
    first_tokens, second_tokens = _name_tokens(first), _name_tokens(second)
    if not first_tokens or not second_tokens:
        return False
    if set(first_tokens) == set(second_tokens):
        return True
    if _ends_with(first_tokens, second_tokens) or _ends_with(second_tokens, first_tokens):
        return True
    return (
        len(first_tokens) > 1
        and len(second_tokens) > 1
        and first_tokens[-1] == second_tokens[-1]
        and first_tokens[0][0] == second_tokens[0][0]
    )


def _drop_reason(item: NewsFinding, as_of: date, max_age_days: int) -> DropReason | None:
    if not item.sources:
        return DropReason.NO_SOURCE
    age_days = (as_of - item.published_on).days
    if age_days > max_age_days:
        return DropReason.TOO_OLD
    if age_days < -NEWS_DATE_SLACK_DAYS:
        return DropReason.FUTURE_DATE
    return None


def _conflict(item: NewsFinding, official: tuple[OfficialAbsence, ...]) -> OfficialConflict | None:
    if item.side is NewsSide.MATCH or item.status is NewsStatus.OTHER:
        return None
    matches = tuple(
        entry
        for entry in official
        if entry.side is item.side and same_player(entry.player, item.subject)
    )
    listed: OfficialAbsence | None
    if len(matches) > 1:
        exact = tuple(
            entry
            for entry in matches
            if set(_name_tokens(entry.player)) == set(_name_tokens(item.subject))
        )
        if len(exact) != 1:
            # A surname shared by more than one listed player is not enough evidence to
            # attach a news claim to whichever entry happened to appear first.
            return None
        listed = exact[0]
    else:
        listed = matches[0] if matches else None
    if listed is None:
        return OfficialConflict.NOT_ON_OFFICIAL_LIST if item.status in _ABSENCES else None
    if item.status in _AVAILABLE:
        return OfficialConflict.CONTRADICTS_OFFICIAL_LIST
    is_absence_claim = item.status in (NewsStatus.OUT, NewsStatus.DOUBTFUL)
    if is_absence_claim and item.status.value != listed.status.value:
        return OfficialConflict.CONTRADICTS_OFFICIAL_LIST
    return None


def _ends_with(name: tuple[str, ...], surname: tuple[str, ...]) -> bool:
    return len(surname) < len(name) and name[-len(surname) :] == surname


def _name_tokens(name: str) -> tuple[str, ...]:
    folded = name.casefold().translate(_TRANSLITERATION)
    decomposed = unicodedata.normalize("NFKD", folded)
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    letters_only = re.sub(r"[^\w\s]", " ", without_accents)
    tokens = tuple(letters_only.replace("_", " ").split())
    return tuple(token for token in tokens if token not in _NAME_SUFFIXES) or tokens
