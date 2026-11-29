"""Constrained Gemini fallback for bookmaker-to-provider team aliases."""

import json
import logging
from typing import Literal

from pydantic import BaseModel, ValidationError

from bet_researcher.integrations.gemini_types import GeminiError, GeminiGateway, GeminiRequest
from bet_researcher.services.fixture_resolver import (
    TeamPairCandidates,
    TeamPairResolver,
    TeamPairSelection,
)
from bet_researcher.services.prompt_library import load_prompt

PROMPT_VERSION = "team_resolver.v1"
logger = logging.getLogger(__name__)


class _SelectionOutput(BaseModel):
    request_id: int
    home_team_id: int | None = None
    away_team_id: int | None = None
    confidence: Literal["low", "medium", "high"] = "low"


class _BatchOutput(BaseModel):
    selections: list[_SelectionOutput]


class GeminiTeamPairResolver(TeamPairResolver):
    """Let Gemini select IDs from provider candidates; never let it invent an ID."""

    def __init__(self, gateway: GeminiGateway) -> None:
        self._gateway = gateway

    async def resolve_many(
        self, requests: tuple[TeamPairCandidates, ...]
    ) -> dict[int, TeamPairSelection]:
        if not requests:
            return {}
        prompt = load_prompt(PROMPT_VERSION)
        items = [
            {
                "request_id": item.request_id,
                "entered_home": item.home_team,
                "entered_away": item.away_team,
                "home_candidates": [
                    {
                        "team_id": team.id,
                        "name": team.name,
                        "country": team.country,
                    }
                    for team in item.home_candidates
                ],
                "away_candidates": [
                    {
                        "team_id": team.id,
                        "name": team.name,
                        "country": team.country,
                    }
                    for team in item.away_candidates
                ],
                "confirmed_fixture_pairs": [
                    {"home_team_id": home_id, "away_team_id": away_id}
                    for home_id, away_id in item.valid_pairs
                ],
            }
            for item in requests
        ]
        request = GeminiRequest(
            system_instruction=prompt.system_instruction,
            prompt=prompt.render(candidate_json=json.dumps(items, ensure_ascii=False)),
            response_schema=_BatchOutput.model_json_schema(),
            thinking_level="low",
        )
        try:
            reply = await self._gateway.generate(request)
            output = _BatchOutput.model_validate_json(reply.text)
        except (GeminiError, ValidationError) as error:
            logger.warning("Gemini team alias resolution failed: %s", error)
            return {}

        by_id = {item.request_id: item for item in requests}
        resolved: dict[int, TeamPairSelection] = {}
        for selection in output.selections:
            item = by_id.get(selection.request_id)
            if item is None or selection.confidence == "low":
                continue
            home_id = selection.home_team_id
            away_id = selection.away_team_id
            if home_id is None or away_id is None:
                continue
            allowed_home = {team.id for team in item.home_candidates}
            allowed_away = {team.id for team in item.away_candidates}
            if home_id not in allowed_home or away_id not in allowed_away:
                logger.warning(
                    "Gemini returned provider IDs outside request %s candidate sets.",
                    item.request_id,
                )
                continue
            if item.valid_pairs and (home_id, away_id) not in item.valid_pairs:
                continue
            resolved[item.request_id] = TeamPairSelection(
                home_team_id=home_id,
                away_team_id=away_id,
                confidence=selection.confidence,
            )
        return resolved
