"""Request and reply shapes for Gemini calls, independent of the google-genai SDK.

Services depend on `GeminiGateway`; tests swap in a fake. Only gemini_client.py imports the SDK.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from bet_researcher.core.errors import DomainError, IntegrationError
from bet_researcher.domain.match_record import require_timezone

ThoughtCallback = Callable[[str], Awaitable[None]]
"""Receives Gemini's thought summaries as they stream in."""

type ThinkingLevel = Literal["low", "medium", "high"]


class GeminiError(IntegrationError):
    """Gemini could not be reached, refused to answer, or returned nothing usable."""


@dataclass(frozen=True, slots=True)
class GeminiImage:
    data: bytes
    mime_type: str


@dataclass(frozen=True, slots=True)
class SearchWindow:
    """Ask Google Search for results published inside this window."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        require_timezone(self.start, "A search window start")
        require_timezone(self.end, "A search window end")
        if self.start >= self.end:
            raise DomainError("A search window must start before it ends.")


@dataclass(frozen=True, slots=True)
class GeminiRequest:
    """One call. A `response_schema` asks for JSON; a `search` window turns on Google Search."""

    system_instruction: str
    prompt: str
    images: tuple[GeminiImage, ...] = ()
    response_schema: Mapping[str, object] | None = None
    search: SearchWindow | None = None
    thinking_level: ThinkingLevel = "low"
    include_thoughts: bool = False


@dataclass(frozen=True, slots=True)
class GroundingSource:
    """A web result Google Search returned. `uri` is Google's link to the page."""

    uri: str
    title: str
    domain: str | None = None


@dataclass(frozen=True, slots=True)
class GroundedSpan:
    """A stretch of the answer (character offsets) and the sources that support it."""

    start: int
    end: int
    source_indices: tuple[int, ...]

    def overlap(self, start: int, end: int) -> int:
        """How many characters of [start, end) this span covers."""
        return max(0, min(end, self.end) - max(start, self.start))


@dataclass(frozen=True, slots=True)
class GeminiReply:
    """Gemini's answer, its thought summaries, and Google Search grounding when used."""

    text: str
    thoughts: tuple[str, ...] = ()
    sources: tuple[GroundingSource, ...] = ()
    spans: tuple[GroundedSpan, ...] = ()
    search_queries: tuple[str, ...] = ()
    search_suggestions_html: str | None = None
    model_version: str | None = None


class GeminiGateway(Protocol):
    """What services need from Gemini."""

    async def generate(
        self, request: GeminiRequest, on_thought: ThoughtCallback | None = None
    ) -> GeminiReply:
        """Run one call. Raises GeminiError when no usable answer comes back."""
        ...
