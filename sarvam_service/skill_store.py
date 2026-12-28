from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from schemas import (
    FamiliarityLevel,
    SkillAssessmentRecord,
    TopicSkillState,
    UserSkillProfile,
)

INITIAL_LOW_CONFIDENCE = 0.25
MIN_CONFIDENCE = 0.15
MAX_CONFIDENCE = 0.95


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def familiarity_from_count(times_worked_on: int) -> FamiliarityLevel:
    if times_worked_on >= 8:
        return "high"
    if times_worked_on >= 3:
        return "medium"
    return "low"


def compute_skill_and_confidence_update(
    *,
    previous_skill: float,
    previous_confidence: float,
    assessed_skill_y: float,
) -> tuple[float, float, float, str]:
    """
    Prompt 1 confidence rule:
    - Start with a low confidence score (0.25).
    - At timestamp t+1, compare new skill estimate Y against earlier estimate X.
    - If Y agrees closely with X (small |Y - X|), confidence increases.
    - If Y diverges significantly from X, confidence drops while skill adapts toward Y.
    """
    delta = round(abs(assessed_skill_y - previous_skill), 1)

    if delta <= 15.0:
        # Close agreement -> strong confidence boost
        gain = 0.06 + 0.14 * (1.0 - delta / 15.0)
        new_conf = min(MAX_CONFIDENCE, round(previous_confidence + gain, 3))
        direction = "increased" if new_conf > previous_confidence else "unchanged"
    elif delta <= 28.0:
        # Moderate proximity -> small confidence gain
        new_conf = min(MAX_CONFIDENCE, round(previous_confidence + 0.02, 3))
        direction = "increased" if new_conf > previous_confidence else "unchanged"
    else:
        # Disagreement -> lower confidence because our prior judgment was off
        new_conf = max(MIN_CONFIDENCE, round(previous_confidence - 0.12, 3))
        direction = "decreased" if new_conf < previous_confidence else "unchanged"

    # Adapt skill estimate faster when prior confidence is low, slower when well-established
    alpha = 0.35 if previous_confidence >= 0.60 else 0.55
    new_skill = round((1.0 - alpha) * previous_skill + alpha * assessed_skill_y, 1)
    return new_skill, new_conf, delta, direction


class SkillStore:
    """Lightweight JSON-file store for user topic skill scores and confidence scores."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load_all(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_all(self, data: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_profile(self, user_id: str) -> UserSkillProfile:
        data = self._load_all()
        raw = data.get(user_id)
        if not raw:
            return UserSkillProfile(user_id=user_id)
        return UserSkillProfile.model_validate(raw)

    def save_profile(self, profile: UserSkillProfile) -> None:
        data = self._load_all()
        data[profile.user_id] = profile.model_dump()
        self._save_all(data)

    def get_or_init_topic(
        self,
        user_id: str,
        topic: str,
        default_skill: float = 35.0,
        times_worked_on: int = 0,
    ) -> TopicSkillState:
        profile = self.get_profile(user_id)
        key = topic.strip().lower()
        if key in profile.topics:
            return profile.topics[key]
        state = TopicSkillState(
            topic=key,
            skill_score=round(default_skill, 1),
            confidence_score=INITIAL_LOW_CONFIDENCE,
            times_worked_on=times_worked_on,
            familiarity=familiarity_from_count(times_worked_on),
            updated_at=utc_now_iso(),
            history=[],
        )
        profile.topics[key] = state
        self.save_profile(profile)
        return state

    def seed_topic(
        self,
        *,
        user_id: str,
        topic: str,
        initial_skill: float,
        times_worked_on: int,
        company_work_summary: str = "",
        personal_work_summary: str = "",
    ) -> TopicSkillState:
        profile = self.get_profile(user_id)
        if company_work_summary:
            profile.company_work_summary = company_work_summary
        if personal_work_summary:
            profile.personal_work_summary = personal_work_summary

        key = topic.strip().lower()
        state = TopicSkillState(
            topic=key,
            skill_score=round(max(0.0, min(100.0, initial_skill)), 1),
            confidence_score=INITIAL_LOW_CONFIDENCE,
            times_worked_on=times_worked_on,
            familiarity=familiarity_from_count(times_worked_on),
            updated_at=utc_now_iso(),
            history=[],
        )
        profile.topics[key] = state
        self.save_profile(profile)
        return state

    def record_reassessment(
        self,
        *,
        user_id: str,
        topic: str,
        assessed_skill_y: float,
        source: str,
        evidence_excerpt: str,
    ) -> tuple[TopicSkillState, SkillAssessmentRecord, str]:
        profile = self.get_profile(user_id)
        key = topic.strip().lower()
        existing = profile.topics.get(key)
        if existing is None:
            existing = TopicSkillState(
                topic=key,
                skill_score=round(assessed_skill_y, 1),
                confidence_score=INITIAL_LOW_CONFIDENCE,
                times_worked_on=0,
                familiarity="low",
                updated_at=utc_now_iso(),
                history=[],
            )

        prev_skill = existing.skill_score
        prev_conf = existing.confidence_score
        new_skill, new_conf, delta, direction = compute_skill_and_confidence_update(
            previous_skill=prev_skill,
            previous_confidence=prev_conf,
            assessed_skill_y=assessed_skill_y,
        )

        record = SkillAssessmentRecord(
            timestamp=utc_now_iso(),
            previous_skill=prev_skill,
            assessed_skill=round(assessed_skill_y, 1),
            new_skill=new_skill,
            agreement_delta=delta,
            previous_confidence=prev_conf,
            new_confidence=new_conf,
            source=source,
            evidence_excerpt=evidence_excerpt[:200],
        )

        existing.skill_score = new_skill
        existing.confidence_score = new_conf
        existing.times_worked_on += 1
        existing.familiarity = familiarity_from_count(existing.times_worked_on)
        existing.updated_at = record.timestamp
        existing.history.append(record)

        profile.topics[key] = existing
        self.save_profile(profile)
        return existing, record, direction
