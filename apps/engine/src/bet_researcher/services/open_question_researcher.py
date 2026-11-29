"""Grounded web research for football questions outside the forecast pipeline."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from bet_researcher.domain.match_record import require_timezone
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiGateway,
    GeminiRequest,
    SearchWindow,
)
from bet_researcher.services.prompt_library import load_prompt

PROMPT_VERSION = "open_question_researcher.v1"
SEARCH_HISTORY_DAYS = 3_653
MAX_ANSWER_CHARS = 8_000
LOGGER = logging.getLogger(__name__)


class OpenQuestionResearchError(ValueError):
    """A grounded answer could not be produced safely."""


@dataclass(frozen=True, slots=True)
class OpenResearchSource:
    uri: str
    title: str
    domain: str | None


@dataclass(frozen=True, slots=True)
class OpenResearchAnswer:
    answer: str
    sources: tuple[OpenResearchSource, ...]
    search_queries: tuple[str, ...]
    prompt_version: str
    model_version: str | None


async def research_open_question(
    gateway: GeminiGateway,
    question: str,
    *,
    as_of: datetime,
) -> OpenResearchAnswer:
    """Search the web and explain a historical, post-match or general football question."""
    require_timezone(as_of, "The research time")
    search_time = as_of.replace(microsecond=0)
    text = question.strip()
    if not text:
        raise OpenQuestionResearchError("The open research question is empty.")
    prompt = load_prompt(PROMPT_VERSION)
    request = GeminiRequest(
        system_instruction=prompt.system_instruction,
        prompt=prompt.render(
            question=text,
            today=search_time.date().isoformat(),
        ),
        search=SearchWindow(
            start=search_time - timedelta(days=SEARCH_HISTORY_DAYS),
            end=search_time + timedelta(minutes=1),
        ),
        thinking_level="low",
    )
    try:
        reply = await gateway.generate(request)
    except GeminiError as error:
        LOGGER.warning("Open football research failed: %s", error)
        raise OpenQuestionResearchError(
            "The football research search is unavailable right now. Try again."
        ) from error
    answer = reply.text.strip()
    if not answer:
        raise OpenQuestionResearchError("The football research search returned no answer.")
    if len(answer) > MAX_ANSWER_CHARS:
        answer = f"{answer[:MAX_ANSWER_CHARS].rstrip()}…"
    return OpenResearchAnswer(
        answer=answer,
        sources=tuple(
            OpenResearchSource(source.uri, source.title, source.domain) for source in reply.sources
        ),
        search_queries=reply.search_queries,
        prompt_version=PROMPT_VERSION,
        model_version=reply.model_version,
    )
