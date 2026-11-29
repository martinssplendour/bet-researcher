"""One match's Gemini research: the news scout, then the analyst (steps 38 to 44).

The scout's checked findings join the fact sheet before the analyst reads it. Each step can
fail on its own and the match still gets a forecast: without news it uses the official list,
and without the analyst it keeps the statistical baseline.
"""

from dataclasses import dataclass, replace
from datetime import datetime

from bet_researcher.domain.team_news import OfficialAbsence
from bet_researcher.integrations.gemini_types import GeminiGateway, ThoughtCallback
from bet_researcher.services.analyst_brief import AnalystBrief
from bet_researcher.services.news_scout import NewsScoutResult, ScoutRequest, scout_news
from bet_researcher.services.research_models import ResearchSelection
from bet_researcher.services.xg_analyst import AnalystResult, run_analyst

NEWS_CONFLICT_FLAG = "news contradicts or adds to the official injury list"
NEWS_UNAVAILABLE_FLAG = "team news search unavailable, official list only"


@dataclass(frozen=True, slots=True)
class MatchIntelligence:
    news: NewsScoutResult
    analysis: AnalystResult


async def research_match(
    gateway: GeminiGateway,
    brief: AnalystBrief,
    official: tuple[OfficialAbsence, ...],
    as_of: datetime,
    predictions: tuple[ResearchSelection, ...] = (),
    on_thought: ThoughtCallback | None = None,
) -> MatchIntelligence:
    """Scout the news, add it to the fact sheet, then run the analyst on the result."""
    scout = ScoutRequest(
        home_team=brief.home_team,
        away_team=brief.away_team,
        competition=brief.competition,
        kickoff=brief.kickoff,
        official=official,
    )
    news = await scout_news(gateway, scout, as_of)
    briefed = replace(
        brief,
        flags=brief.flags + _news_flags(news),
        news=news.check.kept,
        news_available=news.is_available,
    )
    analysis = await run_analyst(gateway, briefed, on_thought, predictions=predictions)
    return MatchIntelligence(news=news, analysis=analysis)


def _news_flags(news: NewsScoutResult) -> tuple[str, ...]:
    if not news.is_available:
        return (NEWS_UNAVAILABLE_FLAG,)
    if any(item.conflict is not None for item in news.check.kept):
        return (NEWS_CONFLICT_FLAG,)
    return ()
