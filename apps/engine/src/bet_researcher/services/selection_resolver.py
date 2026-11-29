"""Use Gemini only to translate natural language into deterministic market inputs."""

import logging
from dataclasses import replace

from pydantic import BaseModel, Field, ValidationError

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.selections import Market, MatchPeriod, Selection
from bet_researcher.integrations.gemini_types import GeminiError, GeminiGateway, GeminiRequest
from bet_researcher.services.prompt_library import load_prompt
from bet_researcher.services.research_models import ResearchSelection

PROMPT_VERSION = "selection_resolver.v1"
MAX_REASON_CHARS = 240
logger = logging.getLogger(__name__)


class _ResolvedOutput(BaseModel):
    prediction_id: str = Field(max_length=8)
    supported: bool
    market: str | None = None
    period: str | None = None
    line: float | None = None
    score_home: int | None = Field(default=None, ge=0, le=20)
    score_away: int | None = Field(default=None, ge=0, le=20)
    reason: str | None = Field(default=None, max_length=MAX_REASON_CHARS)


class _ResolverOutput(BaseModel):
    predictions: list[_ResolvedOutput]


async def resolve_selections(
    gateway: GeminiGateway,
    *,
    home_team: str,
    away_team: str,
    selections: tuple[ResearchSelection, ...],
) -> tuple[ResearchSelection, ...]:
    """Resolve only free-text picks; structured dropdown and ticket picks pass through unchanged."""
    unresolved = tuple(item for item in selections if item.selection is None)
    if not unresolved:
        return selections
    prompt = load_prompt(PROMPT_VERSION)
    request = GeminiRequest(
        system_instruction=prompt.system_instruction,
        prompt=prompt.render(
            home_team=home_team,
            away_team=away_team,
            predictions="\n".join(
                f"- P{index}: {item.prediction}" for index, item in enumerate(unresolved, start=1)
            ),
        ),
        response_schema=_ResolverOutput.model_json_schema(),
        thinking_level="low",
    )
    try:
        reply = await gateway.generate(request)
        output = _ResolverOutput.model_validate_json(reply.text)
    except (GeminiError, ValidationError) as error:
        logger.warning("Natural-language markets could not be resolved: %s", error)
        return tuple(
            item
            if item.selection is not None
            else replace(item, resolution_error="The market wording could not be interpreted.")
            for item in selections
        )

    resolved_values: list[ResearchSelection] = []
    for index, original in enumerate(unresolved, start=1):
        candidate = next(
            (item for item in output.predictions if item.prediction_id.upper() == f"P{index}"),
            None,
        )
        resolved_values.append(_resolve_one(original, candidate))
    resolved_iter = iter(resolved_values)
    return tuple(item if item.selection is not None else next(resolved_iter) for item in selections)


def _resolve_one(
    original: ResearchSelection,
    output: _ResolvedOutput | None,
) -> ResearchSelection:
    if output is None:
        return replace(original, resolution_error="The market wording could not be interpreted.")
    if not output.supported:
        reason = (output.reason or "This prediction is not a supported goal market.").strip()
        return replace(original, resolution_error=reason)
    if output.market is None or output.period is None:
        return replace(
            original,
            resolution_error=(
                "The prediction was understood but its market details were incomplete."
            ),
        )
    try:
        market = Market(output.market)
        period = MatchPeriod(output.period)
        score = (
            (output.score_home, output.score_away)
            if output.score_home is not None and output.score_away is not None
            else None
        )
        selection = Selection(
            market=market,
            period=period,
            line=output.line,
            score=score,
        )
    except (ValueError, DomainError, TypeError) as error:
        logger.info("Resolved market failed domain validation: %s", error)
        return replace(
            original,
            resolution_error="The prediction was understood but could not be calculated safely.",
        )
    return replace(original, selection=selection, resolution_error=None)
