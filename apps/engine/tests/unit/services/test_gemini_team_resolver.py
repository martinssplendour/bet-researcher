import asyncio

import pytest

from bet_researcher.integrations.api_football_models import ApiTeam
from bet_researcher.integrations.gemini_types import (
    GeminiReply,
    GeminiRequest,
    ThoughtCallback,
)
from bet_researcher.services.fixture_resolver import TeamPairCandidates
from bet_researcher.services.gemini_team_resolver import GeminiTeamPairResolver

pytestmark = pytest.mark.unit


class Gateway:
    def __init__(self, text: str) -> None:
        self.text = text
        self.requests: list[GeminiRequest] = []

    async def generate(
        self, request: GeminiRequest, on_thought: ThoughtCallback | None = None
    ) -> GeminiReply:
        del on_thought
        self.requests.append(request)
        return GeminiReply(self.text, model_version="gemini-test")


def _candidates() -> TeamPairCandidates:
    return TeamPairCandidates(
        request_id=7,
        home_team="Malaga CF",
        away_team="Athletic Bilbao",
        home_candidates=(ApiTeam(id=140, name="Malaga", country="Spain"),),
        away_candidates=(ApiTeam(id=531, name="Athletic Club", country="Spain"),),
    )


def test_accepts_only_supplied_candidate_ids() -> None:
    gateway = Gateway(
        '{"selections":[{"request_id":7,"home_team_id":140,'
        '"away_team_id":531,"confidence":"high"}]}'
    )

    resolved = asyncio.run(GeminiTeamPairResolver(gateway).resolve_many((_candidates(),)))

    assert resolved[7].home_team_id == 140
    assert resolved[7].away_team_id == 531
    assert gateway.requests[0].response_schema is not None
    assert gateway.requests[0].search is None


def test_rejects_an_invented_provider_id() -> None:
    gateway = Gateway(
        '{"selections":[{"request_id":7,"home_team_id":999999,'
        '"away_team_id":531,"confidence":"high"}]}'
    )

    resolved = asyncio.run(GeminiTeamPairResolver(gateway).resolve_many((_candidates(),)))

    assert resolved == {}


def test_rejects_pair_not_confirmed_by_dated_fixture_candidates() -> None:
    candidates = TeamPairCandidates(
        request_id=7,
        home_team="Malaga CF",
        away_team="Athletic Bilbao",
        home_candidates=(ApiTeam(id=140, name="Malaga", country="Spain"),),
        away_candidates=(ApiTeam(id=531, name="Athletic Club", country="Spain"),),
        valid_pairs=((140, 999),),
    )
    gateway = Gateway(
        '{"selections":[{"request_id":7,"home_team_id":140,'
        '"away_team_id":531,"confidence":"high"}]}'
    )

    resolved = asyncio.run(GeminiTeamPairResolver(gateway).resolve_many((candidates,)))

    assert resolved == {}
