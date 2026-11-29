"""Validated HTTP request and response contracts for temporary research jobs."""

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bet_researcher.domain.selections import (
    Market,
    MatchPeriod,
    Selection,
    describe_selection,
)
from bet_researcher.services.research_job_store import ResearchJobStatus
from bet_researcher.services.research_models import MatchResearchInput, ResearchSelection
from bet_researcher.services.ticket_reader import (
    MAX_SLIP_IMAGE_BYTES,
    MAX_TICKET_TEXT_CHARS,
    SlipImage,
    TicketReading,
    TicketSource,
    TicketText,
)

MAX_MATCHES_PER_BATCH = 12
MAX_SELECTIONS_PER_MATCH = 6
MAX_SLIP_IMAGE_BASE64_CHARS = ((MAX_SLIP_IMAGE_BYTES + 2) // 3) * 4


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TicketReadRequest(StrictModel):
    """Exactly one source: pasted text, or a base64 image with its MIME type."""

    text: str | None = Field(default=None, max_length=MAX_TICKET_TEXT_CHARS)
    image_base64: str | None = Field(default=None, max_length=MAX_SLIP_IMAGE_BASE64_CHARS)
    mime_type: Literal["image/png", "image/jpeg", "image/webp"] | None = None

    @field_validator("image_base64")
    @classmethod
    def valid_base64(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError("image_base64 must be valid standard base64") from error
        return value

    @model_validator(mode="after")
    def exactly_one_source(self) -> Self:
        has_text = self.text is not None
        has_image = self.image_base64 is not None
        if has_text == has_image:
            raise ValueError("Provide exactly one of text or image_base64")
        if has_image != (self.mime_type is not None):
            raise ValueError("mime_type is required with image_base64 and forbidden with text")
        return self

    def to_domain(self) -> TicketSource:
        if self.text is not None:
            return TicketText(self.text)
        if self.image_base64 is None or self.mime_type is None:  # pragma: no cover - validated
            raise AssertionError("Ticket image source was not validated")
        return SlipImage(base64.b64decode(self.image_base64, validate=True), self.mime_type)


class TicketPickResponse(BaseModel):
    home_team: str
    away_team: str
    prediction: str
    market: Market | None
    period: MatchPeriod | None
    line: float | None
    score: tuple[int, int] | None
    odds: float | None
    as_written: str
    competition: str | None
    kickoff_date: date | None


class UnclearTicketPickResponse(BaseModel):
    as_written: str
    problem: str
    home_team: str
    away_team: str


class TicketReadResponse(BaseModel):
    picks: tuple[TicketPickResponse, ...]
    unclear: tuple[UnclearTicketPickResponse, ...]
    total_odds: float | None
    prompt_version: str
    model_version: str | None

    @classmethod
    def from_domain(cls, reading: TicketReading) -> Self:
        return cls(
            picks=tuple(
                TicketPickResponse(
                    home_team=pick.home_team,
                    away_team=pick.away_team,
                    prediction=pick.prediction,
                    market=pick.market,
                    period=pick.period,
                    line=pick.line,
                    score=pick.score,
                    odds=pick.odds,
                    as_written=pick.as_written,
                    competition=pick.competition,
                    kickoff_date=pick.kickoff_date,
                )
                for pick in reading.picks
            ),
            unclear=tuple(
                UnclearTicketPickResponse(
                    as_written=pick.as_written,
                    problem=pick.problem,
                    home_team=pick.home_team,
                    away_team=pick.away_team,
                )
                for pick in reading.unclear
            ),
            total_odds=reading.total_odds,
            prompt_version=reading.prompt_version,
            model_version=reading.model_version,
        )


class SelectionRequest(StrictModel):
    prediction: Annotated[str | None, Field(max_length=300)] = None
    # Kept temporarily so older browser sessions can still be refreshed.
    market: Market | None = None
    period: MatchPeriod = MatchPeriod.FULL_TIME
    line: float | None = None
    score: tuple[int, int] | None = None
    offered_odds: Annotated[float | None, Field(gt=1.0, le=1000.0)] = None

    @model_validator(mode="after")
    def prediction_or_legacy_market(self) -> Self:
        has_prediction = self.prediction is not None and bool(self.prediction.strip())
        if self.market is None and not has_prediction:
            raise ValueError("Write the prediction you want researched")
        if self.market is not None:
            Selection(
                market=self.market,
                period=self.period,
                line=self.line,
                score=self.score,
            )
        return self

    def to_domain(self) -> ResearchSelection:
        structured = (
            Selection(
                market=self.market,
                period=self.period,
                line=self.line,
                score=self.score,
            )
            if self.market is not None
            else None
        )
        prediction = self.prediction.strip() if self.prediction is not None else ""
        if not prediction:
            if structured is None:  # pragma: no cover - guarded by validation
                raise AssertionError("A selection request was not validated.")
            prediction = describe_selection(structured)
        return ResearchSelection(
            selection=structured,
            prediction=prediction,
            offered_odds=self.offered_odds,
        )


class MatchResearchRequest(StrictModel):
    client_match_id: Annotated[str, Field(min_length=1, max_length=80)]
    fixture_id: Annotated[int | None, Field(gt=0)] = None
    home_team: Annotated[str, Field(min_length=1, max_length=100)]
    away_team: Annotated[str, Field(min_length=1, max_length=100)]
    kickoff: datetime | None = None
    selections: list[SelectionRequest] = Field(
        default_factory=list,
        max_length=MAX_SELECTIONS_PER_MATCH,
    )

    @model_validator(mode="after")
    def validate_match(self) -> Self:
        if self.kickoff is not None and (
            self.kickoff.tzinfo is None or self.kickoff.utcoffset() is None
        ):
            raise ValueError("kickoff must include a timezone")
        if self.home_team.strip().casefold() == self.away_team.strip().casefold():
            raise ValueError("home_team and away_team must be different")
        return self

    def to_domain(self) -> MatchResearchInput:
        return MatchResearchInput(
            client_match_id=self.client_match_id.strip(),
            fixture_id=self.fixture_id,
            home_team=self.home_team.strip(),
            away_team=self.away_team.strip(),
            kickoff=self.kickoff,
            selections=tuple(selection.to_domain() for selection in self.selections),
        )


class ResearchBatchRequest(StrictModel):
    matches: Annotated[
        list[MatchResearchRequest], Field(min_length=1, max_length=MAX_MATCHES_PER_BATCH)
    ]
    replace_job_ids: Annotated[
        list[str], Field(default_factory=list, max_length=MAX_MATCHES_PER_BATCH)
    ]

    @model_validator(mode="after")
    def unique_matches(self) -> Self:
        match_ids = [match.client_match_id for match in self.matches]
        if len(set(match_ids)) != len(match_ids):
            raise ValueError("client_match_id must be unique within a batch")
        return self


class ExpectedGoalsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    home: float
    away: float


class ForecastFactorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    label: str
    effect: float
    reason: str
    side: str
    evidence_ids: tuple[str, ...]


class ResearchSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    uri: str
    title: str
    domain: str | None


class ResearchEvidenceFactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    fact_id: str
    text: str


class ResearchFindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    finding_id: str
    side: str
    subject: str
    status: str
    claim: str
    published_on: date
    confirmed: bool
    conflict: str | None
    sources: tuple[ResearchSourceResponse, ...]


class SelectionForecastResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    prediction: str
    offered_odds: float | None
    market: Market | None
    period: MatchPeriod | None
    line: float | None
    score: tuple[int, int] | None
    probability: float | None
    fair_odds: float | None
    value_edge: float | None
    value_verdict: str | None
    verdict: str
    confidence: str
    explanation: str
    evidence_ids: tuple[str, ...]


class ScorelineForecastResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    home_goals: int
    away_goals: int
    probability: float


class MatchResearchReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    client_match_id: str
    fixture_id: int | None
    home_team: str
    away_team: str
    kickoff: datetime
    baseline_expected_goals: ExpectedGoalsResponse
    expected_goals: ExpectedGoalsResponse
    first_half_expected_goals: ExpectedGoalsResponse | None
    second_half_expected_goals: ExpectedGoalsResponse | None
    confidence: str
    home_summary: str
    away_summary: str
    factors: tuple[ForecastFactorResponse, ...]
    evidence_facts: tuple[ResearchEvidenceFactResponse, ...]
    findings: tuple[ResearchFindingResponse, ...]
    search_suggestions_html: str | None
    selections: tuple[SelectionForecastResponse, ...]
    joint_probability: float | None
    joint_fair_odds: float | None
    top_scorelines: tuple[ScorelineForecastResponse, ...]
    model_version: str
    calculated_at: datetime
    analysis_summary: str = ""


class ResearchJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    job_id: str
    client_match_id: str
    home_team: str
    away_team: str
    kickoff: datetime | None
    status: ResearchJobStatus
    stage: str
    progress: int
    message: str
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    report: MatchResearchReportResponse | None
    error: str | None


class ResearchBatchResponse(BaseModel):
    jobs: tuple[ResearchJobResponse, ...]


class ResearchEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    sequence: int
    event_type: str
    stage: str
    progress: int
    message: str
    created_at: datetime
