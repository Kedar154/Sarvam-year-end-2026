from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, model_validator

TeachingMode = Literal["direct_helping", "partial_assist", "teaching_mode"]
FamiliarityLevel = Literal["low", "medium", "high"]
TaskType = Literal["personal", "staging", "production"]
SaarasMode = Literal["transcribe", "translate", "verbatim", "translit", "codemix"]


class TeachDecideRequest(BaseModel):
    user_id: str = Field(default="default_dev", min_length=1)
    task_description: str = Field(..., min_length=1, description="What the user wants the coding agent to do")
    topic: str = Field(..., min_length=1, description="Topic or concept (e.g. oauth_jwt, rust_async, sql_indexing)")
    skill_level: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description="Optional override (0-100). If omitted, loaded from the user's skill profile.",
    )
    familiarity: FamiliarityLevel | None = Field(
        default=None,
        description="How familiar the user is with this topic (low/medium/high). Derived from times_worked_on if omitted.",
    )
    times_worked_on: int | None = Field(
        default=None,
        ge=0,
        description="How many times the user has worked with this topic/concept.",
    )
    risk_score: float = Field(
        default=0.35,
        ge=0.0,
        le=1.0,
        description="Task risk score (0.0 = safe personal experiment, 1.0 = critical production hotfix).",
    )
    task_type: TaskType = Field(default="personal")
    deadline_hours: float | None = Field(
        default=None,
        ge=0.0,
        description="Hours remaining until the deadline.",
    )
    deadline_at: datetime | None = Field(
        default=None,
        description="Optional timezone-aware ISO deadline timestamp (used if deadline_hours is omitted).",
    )

    @model_validator(mode="after")
    def validate_deadline(self) -> "TeachDecideRequest":
        if self.deadline_hours is None and self.deadline_at is not None:
            dt = self.deadline_at
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            delta_hours = (dt - datetime.now(timezone.utc)).total_seconds() / 3600.0
            self.deadline_hours = max(0.0, round(delta_hours, 2))
        if self.deadline_hours is None:
            self.deadline_hours = 24.0
        return self


class TeachDecideResponse(BaseModel):
    mode: TeachingMode
    mode_label: str
    agent_directive: str
    user_guidance: str
    wrapped_prompt: str
    factors_used: dict[str, object]
    skill_score: float
    confidence_score: float
    prism_probabilities: dict[str, float] | None = None
    prism_choice: str | None = None
    prism_choice_probability: float | None = None
    assessment_source: Literal["sarvam_prism", "hard_guardrail", "deterministic_fallback"]
    reason_codes: list[str]
    latency_ms: float


class TopicSeedInput(BaseModel):
    topic: str = Field(..., min_length=1)
    initial_skill: float | None = Field(default=None, ge=0.0, le=100.0)
    times_worked_on: int = Field(default=0, ge=0)


class SkillSeedRequest(BaseModel):
    user_id: str = Field(default="default_dev", min_length=1)
    company_work_summary: str = Field(
        default="",
        description="Summary of the employee's work inside the company (PRs, services owned, tickets).",
    )
    personal_work_summary: str = Field(
        default="",
        description="Summary of the person's personal projects / GitHub repos.",
    )
    topics: list[TopicSeedInput] = Field(..., min_length=1)


class SkillAssessmentRecord(BaseModel):
    timestamp: str
    previous_skill: float
    assessed_skill: float
    new_skill: float
    agreement_delta: float
    previous_confidence: float
    new_confidence: float
    source: str
    evidence_excerpt: str


class TopicSkillState(BaseModel):
    topic: str
    skill_score: float
    confidence_score: float
    times_worked_on: int
    familiarity: FamiliarityLevel
    updated_at: str
    history: list[SkillAssessmentRecord] = Field(default_factory=list)


class UserSkillProfile(BaseModel):
    user_id: str
    company_work_summary: str = ""
    personal_work_summary: str = ""
    topics: dict[str, TopicSkillState] = Field(default_factory=dict)


class SkillReassessRequest(BaseModel):
    user_id: str = Field(default="default_dev", min_length=1)
    topic: str = Field(..., min_length=1)
    task_description: str = Field(default="")
    user_input: str = Field(
        ...,
        min_length=1,
        description="User's system-design explanation, answer to a partial_assist question, or code review response.",
    )
    override_assessed_skill: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description="Optional manual skill score Y for offline testing without calling Prism.",
    )


class SkillReassessResponse(BaseModel):
    user_id: str
    topic: str
    previous_skill: float
    assessed_skill_y: float
    new_skill: float
    agreement_delta: float
    previous_confidence: float
    new_confidence: float
    confidence_direction: Literal["increased", "unchanged", "decreased"]
    assessment_source: Literal["sarvam_prism", "manual_override", "heuristic_fallback"]
    prism_level_probabilities: dict[str, float] | None = None
    explanation: str


class LokaDictateRequest(BaseModel):
    audio: str = Field(..., description="Base64-encoded 16kHz WAV audio from Loka dictation-engine.ts")
    language: str | None = Field(default=None)
    before: str | None = Field(default=None)
    after: str | None = Field(default=None)


class SpeechTranscribeResponse(BaseModel):
    text: str
    language_code: str | None = None
    mode: str
    model: str = "saaras:v4"
    latency_ms: float


class LokaProxyMessageRequest(BaseModel):
    target_kind: Literal["agent", "task_room"] = "agent"
    target_id: str = Field(..., min_length=1, description="Loka agent UUID or task UUID")
    teach: TeachDecideRequest
    extra_payload: dict[str, object] = Field(default_factory=dict)
