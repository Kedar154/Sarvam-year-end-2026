from __future__ import annotations

import time
from typing import Any

from config import Settings
from sarvam_client import SarvamClient, SarvamError
from schemas import (
    FamiliarityLevel,
    TeachDecideRequest,
    TeachDecideResponse,
    TeachingMode,
)
from skill_store import SkillStore, familiarity_from_count

MODE_LABELS: dict[TeachingMode, str] = {
    "direct_helping": "Direct Helping (Fast Execution)",
    "partial_assist": "Partial Assist (Subtle Verification)",
    "teaching_mode": "Teaching Mode (System-Design Articulation)",
}


def _format_deadline_short(hours: float) -> str:
    if hours < 1.0:
        mins = max(1, round(hours * 60))
        return f"{mins}m"
    if hours < 48.0:
        return f"{int(hours) if hours.is_integer() else round(hours, 1)}h"
    days = hours / 24.0
    return f"{int(days) if days.is_integer() else round(days, 1)}d"


def summarize_mode_reason(decision: TeachDecideResponse) -> str:
    factors = decision.factors_used or {}
    deadline_hours = float(factors.get("deadline_hours", 24.0))
    risk_score = float(factors.get("risk_score", 0.35))
    task_type = str(factors.get("task_type", "personal"))
    skill_level = float(factors.get("skill_level", decision.skill_score))
    reasons = set(decision.reason_codes or [])
    dl = _format_deadline_short(deadline_hours)

    if decision.mode == "direct_helping":
        if "urgent_deadline_under_2h" in reasons or "close_deadline" in reasons or deadline_hours <= 4.0:
            return f"Tight deadline ({dl}) - executing directly to ship fast"
        if "production_tight_deadline" in reasons:
            return f"Production task with tight deadline ({dl}) - executing directly"
        if "critical_risk_score" in reasons or "high_risk_task" in reasons or risk_score >= 0.75:
            return f"High-risk {task_type} task - executing directly"
        if "verified_high_skill" in reasons or "high_skill_level" in reasons or skill_level >= 70.0:
            return f"Strong skill ({round(skill_level)}/100) - skipping lesson"
        return "Executing directly so you can ship without interruption"

    if decision.mode == "partial_assist":
        if "post_guardrail_downgraded_teaching_mode" in reasons:
            return f"Moderate deadline ({dl}) - reviewing key design gaps first"
        return f"Partial familiarity or {dl} deadline - reviewing key design gaps together"

    return f"Low risk, {dl} deadline, and room to learn - designing together first"


def build_agent_directive(mode: TeachingMode, topic: str) -> tuple[str, str]:
    """Return (agent_directive_for_claude_or_codex, user_guidance_for_ui)."""
    if mode == "direct_helping":
        return (
            f"[LOKA TEACHING LAYER: DIRECT_HELPING | topic={topic}] "
            "Act like a normal coding agent. Prioritize speed, accuracy, and minimal interruption. "
            "Do not pause for teaching prompts.",
            "Direct helping active: coding agent runs at full speed because of high skill, tight deadline, or high task risk.",
        )
    if mode == "partial_assist":
        return (
            f"[LOKA TEACHING LAYER: PARTIAL_ASSIST | topic={topic}] "
            "Proceed with implementation, and weave in 1-2 short, subtle verification questions about "
            f"'{topic}' so we can confirm the developer genuinely understands the underlying concept.",
            f"Partial assist active: agent builds while asking subtle check-in questions on '{topic}' to verify understanding.",
        )
    return (
        f"[LOKA TEACHING LAYER: TEACHING_MODE | topic={topic}] "
        "Handle the code implementation while guiding the developer to express the complete system design and workflow "
        f"(components, data flow, failure modes, and expected performance) for '{topic}'. "
        "Do not force manual boilerplate typing; focus the developer on architecture and reasoning.",
        f"Teaching mode active: deadline is relaxed and skill on '{topic}' is still building. "
        "Agents will write the code while you explain the full system design and workflow (by typing or voice).",
    )


def hard_override_check(
    *,
    deadline_hours: float,
    risk_score: float,
    task_type: str,
    skill_level: float,
    confidence_score: float,
) -> tuple[TeachingMode | None, list[str]]:
    """Deterministic hard guardrails enforced before and after Prism."""
    reasons: list[str] = []
    if deadline_hours <= 2.0:
        reasons.append("urgent_deadline_under_2h")
    if risk_score >= 0.85:
        reasons.append("critical_risk_score")
    if task_type == "production" and deadline_hours <= 6.0:
        reasons.append("production_tight_deadline")
    if skill_level >= 85.0 and confidence_score >= 0.65:
        reasons.append("verified_high_skill")

    if reasons:
        return "direct_helping", reasons
    return None, []


def deterministic_fallback_mode(
    *,
    skill_level: float,
    familiarity: FamiliarityLevel,
    risk_score: float,
    task_type: str,
    deadline_hours: float,
) -> tuple[TeachingMode, list[str]]:
    """Fast, safe deterministic fallback when Prism is unavailable, slow, or uncertain."""
    if deadline_hours <= 6.0 or skill_level >= 70.0 or risk_score >= 0.75:
        reasons = []
        if deadline_hours <= 6.0:
            reasons.append("close_deadline")
        if skill_level >= 70.0:
            reasons.append("high_skill_level")
        if risk_score >= 0.75:
            reasons.append("high_risk_task")
        return "direct_helping", reasons

    if (
        deadline_hours >= 24.0
        and skill_level < 45.0
        and familiarity in ("low", "medium")
        and risk_score < 0.75
        and task_type != "production"
    ):
        return "teaching_mode", ["far_deadline", "low_skill", "manageable_risk"]

    return "partial_assist", ["moderate_skill_or_slack", "verify_concept_understanding"]


def heuristic_skill_score_from_text(text: str) -> float:
    """Offline heuristic when SARVAM_API_KEY is missing during local dev/tests."""
    words = text.split()
    lower = text.lower()
    design_signals = [
        "architecture",
        "workflow",
        "latency",
        "cache",
        "retry",
        "fallback",
        "queue",
        "schema",
        "index",
        "rate limit",
        "token",
        "timeout",
        "edge case",
        "rollback",
        "idempotent",
        "async",
        "database",
        "security",
        "auth",
    ]
    hits = sum(1 for sig in design_signals if sig in lower)
    length_bonus = min(35.0, len(words) * 0.6)
    signal_bonus = min(45.0, hits * 7.5)
    return round(min(92.0, max(15.0, 15.0 + length_bonus + signal_bonus)), 1)


class TeachingEngine:
    def __init__(
        self,
        *,
        settings: Settings,
        sarvam: SarvamClient,
        store: SkillStore,
    ) -> None:
        self.settings = settings
        self.sarvam = sarvam
        self.store = store

    async def decide(self, req: TeachDecideRequest) -> TeachDecideResponse:
        t0 = time.perf_counter()
        topic_state = self.store.get_or_init_topic(
            user_id=req.user_id,
            topic=req.topic,
            default_skill=req.skill_level if req.skill_level is not None else 35.0,
            times_worked_on=req.times_worked_on if req.times_worked_on is not None else 0,
        )

        skill_level = req.skill_level if req.skill_level is not None else topic_state.skill_score
        confidence_score = topic_state.confidence_score
        times_worked_on = (
            req.times_worked_on if req.times_worked_on is not None else topic_state.times_worked_on
        )
        familiarity: FamiliarityLevel = (
            req.familiarity if req.familiarity is not None else familiarity_from_count(times_worked_on)
        )
        deadline_hours = float(req.deadline_hours if req.deadline_hours is not None else 24.0)

        factors_used: dict[str, Any] = {
            "skill_level": round(skill_level, 1),
            "confidence_score": confidence_score,
            "familiarity": familiarity,
            "times_worked_on": times_worked_on,
            "risk_score": req.risk_score,
            "task_type": req.task_type,
            "deadline_hours": deadline_hours,
        }

        override_mode, override_reasons = hard_override_check(
            deadline_hours=deadline_hours,
            risk_score=req.risk_score,
            task_type=req.task_type,
            skill_level=skill_level,
            confidence_score=confidence_score,
        )
        if override_mode is not None:
            directive, guidance = build_agent_directive(override_mode, req.topic)
            return TeachDecideResponse(
                mode=override_mode,
                mode_label=MODE_LABELS[override_mode],
                agent_directive=directive,
                user_guidance=guidance,
                wrapped_prompt=f"{directive}\n\nUser Task:\n{req.task_description}",
                factors_used=factors_used,
                skill_score=round(skill_level, 1),
                confidence_score=confidence_score,
                assessment_source="hard_guardrail",
                reason_codes=override_reasons,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        prism_state = {
            "task_description": req.task_description,
            "topic": req.topic,
            "skill_level": round(skill_level, 1),
            "skill_confidence": confidence_score,
            "familiarity": familiarity,
            "times_worked_on": times_worked_on,
            "risk_score": req.risk_score,
            "task_type": req.task_type,
            "deadline_hours": deadline_hours,
        }

        prism_probs: dict[str, float] | None = None
        prism_choice: str | None = None
        prism_prob: float | None = None
        reason_codes: list[str] = []

        try:
            prism_result = await self.sarvam.decide_teaching_mode(prism_state)
            prism_probs = prism_result["probabilities"]
            prism_choice = prism_result["choice"]
            prism_prob = prism_result["choice_probability"]

            if (
                prism_choice in ("direct_helping", "partial_assist", "teaching_mode")
                and prism_prob >= self.settings.prism_min_probability
            ):
                final_mode: TeachingMode = prism_choice  # type: ignore[assignment]
                # Post-check: never allow teaching_mode on tight deadlines or critical risk
                if final_mode == "teaching_mode" and (deadline_hours < 12.0 or req.risk_score >= 0.75):
                    final_mode = "partial_assist" if deadline_hours >= 4.0 else "direct_helping"
                    reason_codes.append("post_guardrail_downgraded_teaching_mode")
                    source = "hard_guardrail"
                else:
                    reason_codes.append("prism_selected_mode")
                    if confidence_score < 0.45:
                        reason_codes.append("low_skill_confidence_worth_verifying")
                    source = "sarvam_prism"
            else:
                final_mode, fb_reasons = deterministic_fallback_mode(
                    skill_level=skill_level,
                    familiarity=familiarity,
                    risk_score=req.risk_score,
                    task_type=req.task_type,
                    deadline_hours=deadline_hours,
                )
                reason_codes = ["prism_below_probability_threshold", *fb_reasons]
                source = "deterministic_fallback"
        except (SarvamError, Exception) as exc:
            final_mode, fb_reasons = deterministic_fallback_mode(
                skill_level=skill_level,
                familiarity=familiarity,
                risk_score=req.risk_score,
                task_type=req.task_type,
                deadline_hours=deadline_hours,
            )
            reason_codes = [f"prism_fallback:{type(exc).__name__}", *fb_reasons]
            source = "deterministic_fallback"

        directive, guidance = build_agent_directive(final_mode, req.topic)
        return TeachDecideResponse(
            mode=final_mode,
            mode_label=MODE_LABELS[final_mode],
            agent_directive=directive,
            user_guidance=guidance,
            wrapped_prompt=f"{directive}\n\nUser Task:\n{req.task_description}",
            factors_used=factors_used,
            skill_score=round(skill_level, 1),
            confidence_score=confidence_score,
            prism_probabilities=prism_probs,
            prism_choice=prism_choice,
            prism_choice_probability=prism_prob,
            assessment_source=source,
            reason_codes=reason_codes,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )
