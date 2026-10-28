"""Shared, serializable domain types. UI actions are separate from evidence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def uid() -> str:
    return uuid4().hex[:12]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Brief(BaseModel):
    name: str = "정산 업무 개선"
    objective: str = "정산 완료가 지연되는 조건을 파악하고 먼저 개선할 단계를 정한다."
    industry: str = "B2B 운영"
    background: str = "여러 담당자가 자료를 취합하고 검토·승인을 진행한다. 원인은 아직 확인되지 않았다."
    organization_size: str = ""
    work_structure: str = ""
    interviewer_expertise: Literal["unknown", "novice", "practitioner", "expert"] = "unknown"
    respondent_expertise: Literal["unknown", "novice", "practitioner", "expert"] = "unknown"
    respondent_role: str = "정산 실무자"
    scheduled_at: str = "미정 (Asia/Seoul)"
    duration_minutes: int = Field(default=40, ge=1, le=240)
    question_limit: int = Field(default=8, ge=1, le=100)
    budget_mode: Literal["soft", "hard"] = "soft"
    count_mode: Literal["main", "all"] = "main"


class PlannedQuestion(BaseModel):
    id: str = Field(default_factory=uid)
    topic_id: str
    topic_label: str
    question: str
    purpose: str
    follow_up: str


class Plan(BaseModel):
    direction: str
    rationale: str
    questions: list[PlannedQuestion]
    previous_findings: list[str] = Field(default_factory=list)
    next_targets: list[str] = Field(default_factory=list)


class Turn(BaseModel):
    id: str = Field(default_factory=uid)
    speaker: Literal["interviewer", "participant", "unknown", "note"]
    text: str
    created_at: str = Field(default_factory=now_iso)
    source: Literal["manual", "demo", "audio", "file"] = "manual"
    question_count: int = Field(default=0, ge=0)
    question_kind: Literal["main", "follow_up"] = "main"
    speaker_label: str = ""


class TranscriptImport(BaseModel):
    """An immutable source snapshot; reviewed turns live separately in Session."""

    id: str = Field(default_factory=uid)
    format: Literal["text", "jsonl"]
    filename: str = ""
    raw_text: str
    turn_ids: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=now_iso)

    @field_validator("filename")
    @classmethod
    def filename_only(cls, value: str) -> str:
        return value.replace("\\", "/").rsplit("/", 1)[-1]


class TurnRevision(BaseModel):
    turn_id: str
    before: Turn
    after: Turn
    created_at: str = Field(default_factory=now_iso)


class Evidence(BaseModel):
    id: str = Field(default_factory=uid)
    turn_id: str
    quote: str
    topic_id: str
    interpretation: str
    kind: Literal["reported", "unattributed", "note"] = "reported"


class TopicStatus(BaseModel):
    topic_id: str
    label: str
    status: Literal["unknown", "partial", "covered"] = "unknown"
    evidence_ids: list[str] = Field(default_factory=list)


class HypothesisEvidenceDirection(BaseModel):
    evidence_id: str
    direction: Literal["support", "counter", "unresolved"]
    reason: str


class HypothesisDirectionReview(BaseModel):
    hypothesis_id: str
    reviewed_statement: str
    evidence_directions: list[HypothesisEvidenceDirection]


class HypothesisDirectionReviews(BaseModel):
    reviews: list[HypothesisDirectionReview]


class Hypothesis(BaseModel):
    id: str = Field(default_factory=uid)
    statement: str
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    counter_evidence_ids: list[str] = Field(default_factory=list)
    status: Literal["candidate", "supported", "mixed", "retired"] = "candidate"
    next_check: str
    direction_review: Literal["not_reviewed", "reviewed", "needs_review"] = "not_reviewed"
    direction_reviewed_statement: str = ""
    evidence_directions: list[HypothesisEvidenceDirection] = Field(default_factory=list)
    unresolved_evidence_ids: list[str] = Field(default_factory=list)


class Recommendation(BaseModel):
    id: str = Field(default_factory=uid)
    topic_id: str
    question: str
    reason: str
    question_kind: Literal["main", "follow_up"] = "main"
    expected_information: str = ""
    based_on_turn_ids: list[str] = Field(default_factory=list)


class ProblemFacet(BaseModel):
    text: str = "미확인"
    evidence_ids: list[str] = Field(default_factory=list)


class ProblemDefinition(BaseModel):
    situation: ProblemFacet = Field(default_factory=ProblemFacet)
    goal: ProblemFacet = Field(default_factory=ProblemFacet)
    obstacle: ProblemFacet = Field(default_factory=ProblemFacet)
    impact: ProblemFacet = Field(default_factory=ProblemFacet)


class NextInterview(BaseModel):
    role: str
    reason: str
    questions: list[str]
    comparison_case: str = "미확인"


class Analysis(BaseModel):
    summary: str = "아직 수집된 대화가 없습니다."
    topics: list[TopicStatus] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    recommendation: Recommendation | None = None
    direction_note: str = "최근 실제 사례부터 확인하세요."
    warnings: list[str] = Field(default_factory=list)
    problem_definition: ProblemDefinition = Field(default_factory=ProblemDefinition)
    next_interviews: list[NextInterview] = Field(default_factory=list)


class RecommendationEvent(BaseModel):
    recommendation: Recommendation
    action: Literal["pin", "unpin", "defer", "dismiss"]
    at_turn: int
    created_at: str = Field(default_factory=now_iso)


class Session(BaseModel):
    id: str = Field(default_factory=uid)
    created_at: str = Field(default_factory=now_iso)
    respondent_role: str = "정산 실무자"
    brief_snapshot: Brief | None = None
    plan: Plan | None = None
    turns: list[Turn] = Field(default_factory=list)
    analysis: Analysis = Field(default_factory=Analysis)
    events: list[RecommendationEvent] = Field(default_factory=list)
    pinned: Recommendation | None = None
    status: Literal["draft", "active", "ended"] = "draft"
    elapsed_seconds: float = 0.0
    question_count_override: int | None = None
    review_note: str = ""
    provider: str = "demo"
    model_name: str = "rules-v1"
    auth_profile_id: str | None = None
    analyzed_turn_count: int = 0
    transcript_revision: int = Field(default=0, ge=0)
    analyzed_transcript_revision: int = Field(default=0, ge=0)
    analyzed_at: str | None = None
    analysis_mode: Literal["live", "post"] = "live"
    transcript_imports: list[TranscriptImport] = Field(default_factory=list)
    turn_revisions: list[TurnRevision] = Field(default_factory=list)
    reviewed_revision: int | None = None


class Project(BaseModel):
    schema_version: int = 1
    id: str = Field(default_factory=uid)
    brief: Brief = Field(default_factory=Brief)
    sessions: list[Session] = Field(default_factory=list)
    updated_at: str = Field(default_factory=now_iso)

    @property
    def current(self) -> Session | None:
        return self.sessions[-1] if self.sessions else None
