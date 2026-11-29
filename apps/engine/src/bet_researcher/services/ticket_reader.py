"""Read pasted text or a screenshot into fixtures and editable predictions.

Gemini preserves each prediction as written. Fixed market codes are optional metadata only;
unusual markets remain researchable instead of being rejected.
"""

import logging
import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from bet_researcher.core.errors import BetResearcherError, DomainError
from bet_researcher.domain.plain_text import is_plain_text
from bet_researcher.domain.selections import Market, MatchPeriod, Selection
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiGateway,
    GeminiImage,
    GeminiRequest,
)
from bet_researcher.services.prompt_library import load_prompt

PROMPT_VERSION = "ticket_reader.v3"
MAX_TICKET_TEXT_CHARS = 5_000
MAX_SLIP_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PICKS = 40
MAX_PLAUSIBLE_PICK_ODDS = 1_000.0
UNSUPPORTED_MARKET = "unsupported"
MARKET_CHOICES = (*(market.value for market in Market), UNSUPPORTED_MARKET)
IMAGE_PLACEHOLDER = "The slip is the attached image."
MAX_TEAM_NAME_CHARS = 80
MAX_TEXT_FIELD_CHARS = 300
PLAIN_MATCHUP_PROBLEM = "No prediction was added. Match research will still run."

_PLAIN_MATCHUP = re.compile(
    r"^(?P<home>.+?)\s+(?:v(?:s)?\.?|versus)\s+(?P<away>.+?)$",
    re.IGNORECASE,
)
_BET_WORD = re.compile(
    r"(?:^|\s)(?:over|under|btts|draw|wins?|handicap|corners?|cards?|"
    r"goals?|score|double\s+chance|both\s+teams|clean\s+sheet)(?:\s|$)",
    re.IGNORECASE,
)

logger = logging.getLogger(__name__)


class InvalidTicketError(BetResearcherError, ValueError):
    """The ticket can't be read at all: empty, too large, or not a supported image."""


class TicketUnreadableError(BetResearcherError):
    """No picks could be read from the ticket. The user should type them instead."""


class TicketReaderUnavailableError(BetResearcherError):
    """AI ticket reading is unavailable for input that needs it."""


@dataclass(frozen=True, slots=True)
class TicketText:
    """Picks pasted or typed into the text box."""

    text: str

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise InvalidTicketError("The ticket is empty.")
        if len(self.text) > MAX_TICKET_TEXT_CHARS:
            raise InvalidTicketError(f"Keep the ticket under {MAX_TICKET_TEXT_CHARS} characters.")


@dataclass(frozen=True, slots=True)
class SlipImage:
    """A bet slip screenshot. Its real type is checked from its bytes, not its file name."""

    data: bytes
    mime_type: str

    def __post_init__(self) -> None:
        if not self.data:
            raise InvalidTicketError("The image is empty.")
        if len(self.data) > MAX_SLIP_IMAGE_BYTES:
            raise InvalidTicketError("The image is larger than 10 MB.")
        if image_type(self.data) != self.mime_type:
            raise InvalidTicketError("Upload a PNG, JPEG or WebP screenshot of the slip.")


TicketSource = TicketText | SlipImage


@dataclass(frozen=True, slots=True)
class ReadPick:
    """A fixture and the prediction exactly as the user supplied it."""

    home_team: str
    away_team: str
    prediction: str
    odds: float | None
    as_written: str
    market: Market | None = None
    period: MatchPeriod | None = None
    line: float | None = None
    score: tuple[int, int] | None = None
    competition: str | None = None
    kickoff_date: date | None = None


@dataclass(frozen=True, slots=True)
class UnclearPick:
    """A pick the user must confirm or edit, and why."""

    as_written: str
    problem: str
    home_team: str = ""
    away_team: str = ""


@dataclass(frozen=True, slots=True)
class TicketReading:
    picks: tuple[ReadPick, ...]
    unclear: tuple[UnclearPick, ...]
    total_odds: float | None
    prompt_version: str
    model_version: str | None


class _PickOutput(BaseModel):
    as_written: str = Field(max_length=MAX_TEXT_FIELD_CHARS)
    home_team: str = Field(max_length=MAX_TEAM_NAME_CHARS)
    away_team: str = Field(max_length=MAX_TEAM_NAME_CHARS)
    competition: str | None = Field(default=None, max_length=MAX_TEAM_NAME_CHARS)
    kickoff_date: str | None = Field(default=None, max_length=10, description="YYYY-MM-DD")
    market: str = Field(json_schema_extra={"enum": list(MARKET_CHOICES)})
    period: Literal["full_time", "first_half", "second_half"] = "full_time"
    line: float | None = None
    score_home: int | None = None
    score_away: int | None = None
    odds: float | None = None


class _TicketOutput(BaseModel):
    picks: list[_PickOutput]
    total_odds: float | None = None


def image_type(data: bytes) -> str | None:
    """The image's real type from its first bytes: PNG, JPEG or WebP, else None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def read_ticket(gateway: GeminiGateway | None, source: TicketSource) -> TicketReading:
    """Read the ticket. Raises TicketUnreadableError when no picks can be read."""
    direct_matchups: tuple[UnclearPick, ...] = ()
    if isinstance(source, TicketText):
        direct_matchups, remaining_text = _extract_plain_matchups(source.text)
        if len(direct_matchups) > MAX_PICKS:
            raise TicketUnreadableError(f"A ticket can have at most {MAX_PICKS} picks.")
        if not remaining_text:
            return TicketReading(
                picks=(),
                unclear=direct_matchups,
                total_odds=None,
                prompt_version=PROMPT_VERSION,
                model_version=None,
            )
        source = TicketText(remaining_text)

    if gateway is None:
        raise TicketReaderUnavailableError("Ticket reading is not configured.")

    prompt = load_prompt(PROMPT_VERSION)
    request = GeminiRequest(
        system_instruction=prompt.system_instruction,
        prompt=prompt.render(
            ticket_text=source.text if isinstance(source, TicketText) else IMAGE_PLACEHOLDER
        ),
        images=(GeminiImage(source.data, source.mime_type),)
        if isinstance(source, SlipImage)
        else (),
        response_schema=_TicketOutput.model_json_schema(),
    )
    try:
        reply = await gateway.generate(request)
        output = _TicketOutput.model_validate_json(reply.text)
    except (GeminiError, ValidationError) as error:
        logger.warning("Ticket could not be read: %s", error)
        raise TicketUnreadableError(
            "We couldn't read this ticket. Please type the picks instead."
        ) from error
    if not output.picks:
        raise TicketUnreadableError("We couldn't find any picks on this ticket.")
    if len(output.picks) + len(direct_matchups) > MAX_PICKS:
        raise TicketUnreadableError(f"A ticket can have at most {MAX_PICKS} picks.")
    checked = [_check_pick(pick) for pick in output.picks]
    return TicketReading(
        picks=tuple(item for item in checked if isinstance(item, ReadPick)),
        unclear=direct_matchups + tuple(item for item in checked if isinstance(item, UnclearPick)),
        total_odds=output.total_odds if _is_valid_odds(output.total_odds) else None,
        prompt_version=PROMPT_VERSION,
        model_version=reply.model_version,
    )


def _extract_plain_matchups(text: str) -> tuple[tuple[UnclearPick, ...], str]:
    """Take obvious team-only lines out before AI ticket parsing.

    These lines need fixture resolution, not bet-market interpretation. Ambiguous lines stay in
    the remaining text and continue through the normal Gemini ticket reader.
    """
    matchups: list[UnclearPick] = []
    remaining: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matchup = _plain_matchup(line)
        if matchup is None:
            remaining.append(line)
        else:
            matchups.append(matchup)
    return tuple(matchups), "\n".join(remaining)


def _plain_matchup(line: str) -> UnclearPick | None:
    match = _PLAIN_MATCHUP.fullmatch(line)
    if match is None or "@" in line or _BET_WORD.search(line):
        return None
    home = match.group("home").strip()
    away = match.group("away").strip()
    if (
        not home
        or not away
        or len(home) > MAX_TEAM_NAME_CHARS
        or len(away) > MAX_TEAM_NAME_CHARS
        or home.casefold() == away.casefold()
        or not is_plain_text(f"{home} {away}")
    ):
        return None
    return UnclearPick(
        as_written=line,
        problem=PLAIN_MATCHUP_PROBLEM,
        home_team=home,
        away_team=away,
    )


def _check_pick(pick: _PickOutput) -> ReadPick | UnclearPick:
    home, away = pick.home_team.strip(), pick.away_team.strip()
    as_written = pick.as_written.strip() or f"{home} v {away}"

    def unclear(problem: str) -> UnclearPick:
        return UnclearPick(as_written, problem, home, away)

    competition = (pick.competition or "").strip() or None
    user_text = " ".join(value for value in (home, away, as_written, competition) if value)
    names_ok = (
        bool(home and away)
        and is_plain_text(user_text)
        and not any(separator in user_text for separator in ("\r", "\n", "\u2028", "\u2029"))
    )
    if not names_ok or home.casefold() == away.casefold():
        return unclear("We couldn't tell which two teams this pick is for.")
    if pick.odds is not None and not _is_valid_odds(pick.odds, MAX_PLAUSIBLE_PICK_ODDS):
        return unclear("The odds on this pick don't look right.")
    period = MatchPeriod(pick.period)
    try:
        parsed_market = Market(pick.market)
        Selection(
            market=parsed_market,
            period=period,
            line=pick.line,
            score=_score(pick),
        )
        market: Market | None = parsed_market
    except (ValueError, DomainError):
        market = None
    return ReadPick(
        home_team=home,
        away_team=away,
        prediction=as_written,
        odds=pick.odds,
        as_written=as_written,
        market=market,
        period=period if market is not None else None,
        line=pick.line,
        score=_score(pick),
        competition=competition,
        kickoff_date=_parse_date(pick.kickoff_date),
    )


def _score(pick: _PickOutput) -> tuple[int, int] | None:
    if pick.score_home is None or pick.score_away is None:
        return None
    return (pick.score_home, pick.score_away)


def _is_valid_odds(odds: float | None, ceiling: float = math.inf) -> bool:
    return odds is not None and math.isfinite(odds) and 1.0 < odds <= ceiling


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None
