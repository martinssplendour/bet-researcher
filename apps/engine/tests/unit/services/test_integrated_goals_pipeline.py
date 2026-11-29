import asyncio
import json
from datetime import UTC, datetime

import pytest

from bet_researcher.domain.match_record import MatchRecord
from bet_researcher.domain.selections import Market, Selection
from bet_researcher.integrations.api_football_analysis_models import (
    ApiStandings,
    ApiTeamStatistics,
)
from bet_researcher.integrations.api_football_models import ApiFixture
from bet_researcher.integrations.gemini_types import (
    GeminiReply,
    GeminiRequest,
    GroundedSpan,
    GroundingSource,
    ThoughtCallback,
)
from bet_researcher.services.api_football_fact_sheet_source import LoadedStatisticalFactSheet
from bet_researcher.services.integrated_goals_pipeline import IntegratedGoalsAnalysisPipeline
from bet_researcher.services.research_models import (
    GoalsAnalysis,
    MatchResearchInput,
    ResearchSelection,
)
from bet_researcher.services.statistical_fact_sheet import build_statistical_fact_sheet

pytestmark = pytest.mark.unit
KICKOFF = datetime(2026, 12, 1, 20, tzinfo=UTC)


def _fixture() -> ApiFixture:
    return ApiFixture.model_validate(
        {
            "fixture": {"id": 900, "date": KICKOFF.isoformat(), "status": {"short": "NS"}},
            "league": {"id": 39, "name": "Premier League", "season": 2026},
            "teams": {
                "home": {"id": 42, "name": "Arsenal"},
                "away": {"id": 49, "name": "Chelsea"},
            },
            "goals": {"home": None, "away": None},
        }
    )


def _statistics(team_id: int, name: str) -> ApiTeamStatistics:
    return ApiTeamStatistics.model_validate(
        {
            "league": {"id": 39, "name": "Premier League", "season": 2026},
            "team": {"id": team_id, "name": name},
            "fixtures": {
                "played": {"total": 10},
                "wins": {"total": 5},
                "draws": {"total": 3},
                "loses": {"total": 2},
            },
            "goals": {
                "for": {"total": {"total": 16}, "average": {"total": "1.6"}},
                "against": {"total": {"total": 10}, "average": {"total": "1.0"}},
            },
        }
    )


def _standings() -> tuple[ApiStandings, ...]:
    entries = [
        {
            "rank": rank,
            "team": {"id": team_id, "name": name},
            "points": 25 - rank,
            "goalsDiff": 8 - rank,
            "group": "Premier League",
        }
        for rank, team_id, name in ((1, 42, "Arsenal"), (2, 49, "Chelsea"))
    ]
    return (
        ApiStandings.model_validate(
            {
                "league": {
                    "id": 39,
                    "name": "Premier League",
                    "season": 2026,
                    "standings": [entries],
                }
            }
        ),
    )


def _history() -> tuple[MatchRecord, ...]:
    return tuple(
        MatchRecord(
            fixture_id=index,
            kickoff=datetime(2026, 10, index, tzinfo=UTC),
            season=2026,
            competition_id=39,
            home_team_id=42 if index % 2 else 50,
            away_team_id=49 if index % 2 else 42,
            home_goals=2,
            away_goals=1,
        )
        for index in range(1, 7)
    )


def _loaded() -> LoadedStatisticalFactSheet:
    fixture = _fixture()
    return LoadedStatisticalFactSheet(
        fixture=fixture,
        competition_name="Premier League",
        sheet=build_statistical_fact_sheet(
            fixture=fixture,
            historical_matches=_history(),
            standings=_standings(),
            home_statistics=_statistics(42, "Arsenal"),
            away_statistics=_statistics(49, "Chelsea"),
            injuries=(),
            head_to_head=(),
            odds=(),
        ),
    )


class FakeSource:
    def __init__(self) -> None:
        self.prepared: tuple[MatchResearchInput, ...] = ()

    async def prepare(self, matches: tuple[MatchResearchInput, ...]) -> None:
        self.prepared = matches

    async def load(self, match: MatchResearchInput) -> LoadedStatisticalFactSheet:
        assert match.fixture_id == 900
        return _loaded()


class FakeGemini:
    def __init__(self, replies: tuple[GeminiReply, ...]) -> None:
        self._replies = list(replies)
        self.requests: list[GeminiRequest] = []

    async def generate(
        self, request: GeminiRequest, on_thought: ThoughtCallback | None = None
    ) -> GeminiReply:
        del on_thought
        self.requests.append(request)
        return self._replies.pop(0)


def _match() -> MatchResearchInput:
    return MatchResearchInput(
        client_match_id="match-1",
        fixture_id=900,
        home_team="Arsenal",
        away_team="Chelsea",
        kickoff=KICKOFF,
        selections=(ResearchSelection(Selection(Market.TOTAL_OVER, line=2.5)),),
    )


def test_connected_pipeline_preserves_baseline_grounding_and_adjustment_evidence() -> None:
    line = "FINDING | home | Gabriel | out | confirmed | 2026-11-26 | Gabriel is out."
    news = GeminiReply(
        text=line,
        sources=(GroundingSource("https://grounding.example/club", "Club update", "club.test"),),
        spans=(GroundedSpan(0, len(line), (0,)),),
        search_queries=("Arsenal team news",),
        search_suggestions_html="<div>Arsenal team news</div>",
        model_version="gemini-news",
    )
    analyst = GeminiReply(
        text=json.dumps(
            {
                "home": {
                    "multiplier": 0.95,
                    "confidence": "medium",
                    "factors": [
                        {
                            "factor": "news",
                            "multiplier": 0.95,
                            "reason": "Gabriel is out.",
                            "evidence": ["N1"],
                        }
                    ],
                },
                "away": {"multiplier": 1.0, "confidence": "high", "factors": []},
                "summary": "The verified absence slightly reduces the home goal forecast.",
            }
        ),
        model_version="gemini-analyst",
    )
    source = FakeSource()
    pipeline = IntegratedGoalsAnalysisPipeline(
        source,
        FakeGemini((news, analyst)),
        clock=lambda: datetime(2026, 11, 27, 12, tzinfo=UTC),
    )
    match = _match()
    progress: list[tuple[str, int]] = []

    async def run() -> GoalsAnalysis:
        await pipeline.prepare((match,))

        async def report(stage: str, percent: int, message: str) -> None:
            del message
            progress.append((stage, percent))

        return await pipeline.analyze(match, report)

    result = asyncio.run(run())

    assert source.prepared == (match,)
    assert result.baseline == _loaded().sheet.baseline_expected_goals
    assert result.final.home == pytest.approx(result.baseline.home * 0.95)
    assert result.final.away == pytest.approx(result.baseline.away)
    assert result.confidence == "medium"
    assert result.analysis_summary == (
        "The verified absence slightly reduces the home goal forecast."
    )
    assert result.factors[0].side == "home"
    assert result.factors[0].evidence_ids == ("N1",)
    assert result.evidence_facts[0].fact_id == "league.scoring"
    assert result.findings[0].finding_id == "N1"
    assert result.findings[0].sources[0].domain == "club.test"
    assert result.search_suggestions_html == "<div>Arsenal team news</div>"
    assert result.resolved_fixture_id == 900
    assert result.resolved_home_team == "Arsenal"
    assert result.resolved_away_team == "Chelsea"
    assert result.resolved_kickoff == KICKOFF
    assert progress == [
        ("evidence", 12),
        ("markets", 42),
        ("baseline", 50),
        ("team_news", 62),
        ("analysis", 80),
    ]
