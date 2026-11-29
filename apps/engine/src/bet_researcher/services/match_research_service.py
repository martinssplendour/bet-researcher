"""Price structured goal markets and attach evidence-bound AI explanations."""

from datetime import UTC, datetime

from bet_researcher.core.errors import DomainError
from bet_researcher.domain.goal_timing import split_expected_goals
from bet_researcher.domain.market_probabilities import (
    joint_probability,
    selection_probability,
    timed_joint_probability,
)
from bet_researcher.domain.odds import expected_return, fair_odds, value_verdict
from bet_researcher.domain.scoreline_model import ScorelineTable, build_scoreline_table
from bet_researcher.domain.selections import MatchPeriod
from bet_researcher.domain.verdict import label_for
from bet_researcher.services.research_models import (
    Confidence,
    GoalsAnalysisPipeline,
    MatchResearchInput,
    MatchResearchReport,
    PredictionAssessment,
    ProgressReporter,
    ResearchSelection,
    ScorelineForecast,
    SelectionForecast,
)


async def research_match(
    pipeline: GoalsAnalysisPipeline,
    match: MatchResearchInput,
    progress: ProgressReporter,
) -> MatchResearchReport:
    """Run goals analysis once, then calculate every resolved selection from score tables."""
    analysis = await pipeline.analyze(match, progress)
    await progress("predictions", 85, "Calculating each prediction from the match evidence.")
    full_time_table = build_scoreline_table(analysis.final)
    fallback_periods = split_expected_goals(analysis.final, None)
    first_half_goals = analysis.first_half_expected_goals or fallback_periods.first_half
    second_half_goals = analysis.second_half_expected_goals or fallback_periods.second_half
    first_half_table = build_scoreline_table(first_half_goals)
    second_half_table = build_scoreline_table(second_half_goals)
    resolved = analysis.resolved_selections or match.selections
    forecasts = tuple(
        _selection_forecast(
            research_selection,
            _selection_table(
                research_selection.selection.period
                if research_selection.selection is not None
                else None,
                full_time_table,
                first_half_table,
                second_half_table,
            ),
            analysis.prediction_assessments[index]
            if index < len(analysis.prediction_assessments)
            else None,
            analysis.confidence,
        )
        for index, research_selection in enumerate(resolved)
    )
    all_structured = bool(resolved) and all(item.selection is not None for item in resolved)
    joint = None
    if all_structured:
        structured = tuple(item.selection for item in resolved if item.selection is not None)
        periods = {selection.period for selection in structured}
        if periods == {MatchPeriod.FULL_TIME}:
            joint = joint_probability(full_time_table, structured)
        elif periods == {MatchPeriod.FIRST_HALF}:
            joint = joint_probability(first_half_table, structured)
        elif periods == {MatchPeriod.SECOND_HALF}:
            joint = joint_probability(second_half_table, structured)
        else:
            joint = timed_joint_probability(first_half_table, second_half_table, structured)
    await progress("report", 96, "Preparing the goals-first research report.")
    home_team = analysis.resolved_home_team or match.home_team
    away_team = analysis.resolved_away_team or match.away_team
    kickoff = analysis.resolved_kickoff or match.kickoff
    if kickoff is None:
        raise DomainError("The match kickoff could not be resolved.")
    return MatchResearchReport(
        client_match_id=match.client_match_id,
        fixture_id=analysis.resolved_fixture_id or match.fixture_id,
        home_team=home_team,
        away_team=away_team,
        kickoff=kickoff,
        baseline_expected_goals=analysis.baseline,
        expected_goals=analysis.final,
        confidence=analysis.confidence,
        home_summary=analysis.home_summary,
        away_summary=analysis.away_summary,
        factors=analysis.factors,
        evidence_facts=analysis.evidence_facts,
        findings=analysis.findings,
        search_suggestions_html=analysis.search_suggestions_html,
        selections=forecasts,
        joint_probability=joint,
        joint_fair_odds=_fair_odds_or_none(joint),
        top_scorelines=tuple(
            ScorelineForecast(
                home_goals=home,
                away_goals=away,
                probability=probability,
            )
            for home, away, probability in full_time_table.most_likely()
        ),
        model_version=analysis.model_version,
        calculated_at=datetime.now(UTC),
        analysis_summary=analysis.analysis_summary,
        first_half_expected_goals=first_half_goals,
        second_half_expected_goals=second_half_goals,
    )


def _selection_forecast(
    research_selection: ResearchSelection,
    table: ScorelineTable,
    assessment: PredictionAssessment | None,
    match_confidence: Confidence,
) -> SelectionForecast:
    structured = research_selection.selection
    explanation = (
        assessment.explanation
        if assessment is not None
        else "The calculation uses the teams' recent goal record and the expected-goals forecast."
    )
    confidence = assessment.confidence if assessment is not None else match_confidence
    if structured is None:
        return SelectionForecast(
            prediction=research_selection.prediction,
            offered_odds=research_selection.offered_odds,
            market=None,
            period=None,
            line=None,
            score=None,
            probability=None,
            fair_odds=None,
            value_edge=None,
            value_verdict=None,
            verdict="unavailable",
            confidence="low",
            explanation=research_selection.resolution_error or explanation,
            evidence_ids=assessment.evidence_ids if assessment is not None else (),
        )
    probability = selection_probability(table, structured)
    offered_odds = research_selection.offered_odds
    return SelectionForecast(
        prediction=research_selection.prediction,
        offered_odds=offered_odds,
        market=structured.market,
        period=structured.period,
        line=structured.line,
        score=structured.score,
        probability=probability,
        fair_odds=_fair_odds_or_none(probability),
        value_edge=expected_return(probability, offered_odds)
        if offered_odds is not None and probability > 0
        else None,
        value_verdict=value_verdict(probability, offered_odds).value
        if offered_odds is not None and probability > 0
        else None,
        verdict=label_for(probability).value,
        confidence=confidence,
        explanation=explanation,
        evidence_ids=assessment.evidence_ids if assessment is not None else (),
    )


def _selection_table(
    period: MatchPeriod | None,
    full_time: ScorelineTable,
    first_half: ScorelineTable,
    second_half: ScorelineTable,
) -> ScorelineTable:
    if period is MatchPeriod.FIRST_HALF:
        return first_half
    if period is MatchPeriod.SECOND_HALF:
        return second_half
    return full_time


def _fair_odds_or_none(probability: float | None) -> float | None:
    return fair_odds(probability) if probability is not None and probability > 0 else None
