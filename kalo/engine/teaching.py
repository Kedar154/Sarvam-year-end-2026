"""Structured, task-specific teaching plan and turn state machine for Assist and You Lead modes.

Adapted from QnA (f6db305) sarvam_service/lead_pipeline.py to run directly inside Kalo's
existing task lifecycle without changing mode triggers, risk checks, or approval gates.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from engine.knowledge_graph import (
    ASSISTANCE_AI_RESOLVED,
    ASSISTANCE_EXPLANATION,
    ATTRIBUTION_AI,
    ATTRIBUTION_ASSISTED,
    ATTRIBUTION_EXPOSURE,
    ATTRIBUTION_SOLO,
    classify_attribution,
    derive_assistance_level,
    resolve_concept_id,
)

logger = logging.getLogger(__name__)

VALID_ACTIONS = frozenset({"answer", "uncertainty", "clarification", "question_feedback", "skip", "retry"})
MAX_EVENT_IDS = 128


class TeachingError(Exception):
    """Recoverable teaching generation or assessment failure."""


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TeachingOption(_Contract):
    id: Literal["A", "B", "C", "D"]
    text: str = Field(min_length=4, max_length=600)
    acceptable: bool
    feedback: str = Field(min_length=10, max_length=1200)


class TeachingDecision(_Contract):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,79}$")
    component: str = Field(min_length=3, max_length=120)
    skill_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,99}$")
    skill_name: str = Field(min_length=3, max_length=120)
    requirement_excerpt: str = Field(min_length=5, max_length=500)
    objective: str = Field(min_length=10, max_length=500)
    explanation: str = Field(min_length=30, max_length=1800)
    example: str = Field(min_length=15, max_length=1000)
    context: str = Field(min_length=20, max_length=1400)
    question: str = Field(min_length=15, max_length=600)
    options: list[TeachingOption] = Field(min_length=4, max_length=4)
    rubric: list[str] = Field(min_length=1, max_length=4)
    depends_on: list[str] = Field(default_factory=list, max_length=5)
    default_resolution: str = Field(min_length=10, max_length=1000)

    @model_validator(mode="after")
    def validate_question(self) -> TeachingDecision:
        if {o.id for o in self.options} != {"A", "B", "C", "D"}:
            raise ValueError("Use four unique option IDs A through D.")
        if len({o.text.strip().lower() for o in self.options}) != 4:
            raise ValueError("Options must be distinct.")
        if not any(o.acceptable for o in self.options) or all(o.acceptable for o in self.options):
            raise ValueError("Include a valid choice and meaningful misconceptions.")
        if "?" not in self.question or re.search(
            r"what components and data flow|which failure or edge case",
            self.question,
            re.IGNORECASE,
        ):
            raise ValueError("Ask a focused task-specific decision question.")
        return self


class TeachingPlan(_Contract):
    title: str = Field(min_length=5, max_length=160)
    constraints: list[str] = Field(min_length=1, max_length=12)
    assumptions: list[str] = Field(default_factory=list, max_length=8)
    decisions: list[TeachingDecision] = Field(min_length=2, max_length=6)

    @model_validator(mode="after")
    def validate_dependencies(self) -> TeachingPlan:
        seen: set[str] = set()
        for decision in self.decisions:
            if decision.id in seen or any(dep not in seen for dep in decision.depends_on):
                raise ValueError("Decision IDs must be unique and dependencies ordered without cycles.")
            seen.add(decision.id)
        return self


class QualityReview(_Contract):
    approved: bool
    issues: list[str] = Field(default_factory=list, max_length=12)


class TeachingFeedback(_Contract):
    explanation: str = Field(min_length=15, max_length=1800)
    resolution: str = Field(default="", max_length=1200)


class TeachingScaffold(_Contract):
    explanation: str = Field(min_length=20, max_length=2000)
    example: str = Field(min_length=15, max_length=1200)
    context: str = Field(min_length=20, max_length=1400)
    question: str = Field(min_length=15, max_length=600)
    options: list[TeachingOption] = Field(min_length=4, max_length=4)
    rubric: list[str] = Field(min_length=1, max_length=4)


GenerateJsonFn = Callable[[type[BaseModel], str, dict[str, Any]], Awaitable[dict[str, Any]]]
AssessResponseFn = Callable[[str, dict[str, Any], str], Awaitable[dict[str, Any]]]

PLAN_INSTRUCTIONS = (
    "Decompose this developer task into 2-6 ordered design decisions covering its key concepts. "
    "Generate a complete implementable plan through focused teaching, not coding exercises. "
    "Every decision needs a short verbatim contiguous excerpt from the task that motivates it. "
    "Map each decision's skill_id to a curated Level-2 concept ID from skills.concept_graph_catalogue whenever one fits "
    "(e.g., caching_ttl, pagination_filtering, grpo, oauth_jwt, streaming_etl, linear_regression); "
    "only invent a new concise snake_case concept ID if no curated concept applies. "
    "Make every question self-contained with task-specific constraints, four plausible options, "
    "option-specific misconception feedback, an objective rubric and a viable default resolution. "
    "Accept multiple alternatives when the stated constraints permit them. "
    "Do not ask generic components/data-flow questions. "
    "Explain new concepts concretely; learner profiles are estimates, not proof of mastery. "
    "Preserve ALL user constraints in the plan and label extra assumptions. Do not implement anything."
)

REVIEW_INSTRUCTIONS = (
    "Review a proposed teaching plan against the original task. Reject unrelated or generic questions, "
    "missing critical task decisions/constraints, missing context, misleading explanations, incorrect answer keys, "
    "indistinguishable options and rubrics that reject valid alternatives. Each question must assess one "
    "concrete design decision with sufficient information. "
    "Reject only substantive correctness or relevance problems, not stylistic preferences. "
    "Return approved=true if usable."
)

FEEDBACK_INSTRUCTIONS = (
    "Give concise educational feedback grounded in the supplied rubric assessment. Explain specific "
    "misconceptions and valid trade-offs. Do not invent correctness or contradict the assessment. "
    "If valid, give a standalone implementable decision resolution. Never include raw learner quotations "
    "in the resolution. For uncertainty, clarification, or question feedback, explain helpfully without crediting an answer."
)

SCAFFOLD_INSTRUCTIONS = (
    "Explain this same decision more simply with a concrete example, addressing the user's "
    "clarification, uncertainty, or feedback. Ask a smaller self-contained MCQ with four options and custom input. "
    "Preserve the original objective, constraints, rubric correctness, and valid alternatives."
)


async def build_plan(
    generate_json: GenerateJsonFn,
    task_text: str,
    skills_context: dict[str, Any],
) -> TeachingPlan:
    """Generate and quality-review a task-specific teaching plan (up to 2 attempts)."""
    problems: list[str] = []
    proposal: dict[str, Any] | None = None
    for _ in range(2):
        try:
            proposal = await generate_json(
                TeachingPlan,
                PLAN_INSTRUCTIONS,
                {
                    "task": task_text,
                    "skills": skills_context,
                    "previous_validation_issues": problems,
                    "previous_proposal": proposal,
                },
            )
            plan = TeachingPlan.model_validate(proposal)
            for decision in plan.decisions:
                match = re.search(re.escape(decision.requirement_excerpt), task_text, re.IGNORECASE)
                if not match:
                    raise ValueError("Every requirement excerpt must appear verbatim in the task.")
                decision.requirement_excerpt = match.group(0)
            review_raw = await generate_json(
                QualityReview,
                REVIEW_INSTRUCTIONS,
                {"task": task_text, "plan": plan.model_dump()},
            )
            review = QualityReview.model_validate(review_raw)
            if not review.approved or review.issues:
                raise ValueError("; ".join(review.issues) or "Plan quality review failed.")
            return plan
        except Exception as exc:
            problems = [str(exc)[:1000]]
            logger.warning("Teaching plan validation failed: %s", problems[0])
    raise TeachingError(
        "A validated teaching plan could not be prepared. Retry teaching or end learning to continue."
    )


def current_decision(lesson: dict[str, Any] | None) -> TeachingDecision | None:
    """Return the first unresolved decision in the plan, or None if finished/unavailable."""
    if not lesson or not lesson.get("plan"):
        return None
    plan = TeachingPlan.model_validate(lesson["plan"])
    resolved = lesson.get("resolved") or {}
    return next((d for d in plan.decisions if d.id not in resolved), None)


def public_lesson(lesson: dict[str, Any] | None) -> dict[str, Any] | None:
    """Sanitized lesson payload safe to return to browsers (omits answer keys and rubrics)."""
    if not isinstance(lesson, dict):
        return None
    plan = lesson.get("plan")
    resolved = lesson.get("resolved") or {}
    assisted = lesson.get("assisted") or {}
    known_skills = lesson.get("known_skills") or {}
    decision = current_decision(lesson)
    current: dict[str, Any] | None = None
    if decision is not None and not lesson.get("error") and lesson.get("status") != "released":
        ai_explained_map = lesson.get("ai_explained") or {}
        hide_intro = bool(known_skills.get(decision.skill_id)) and not bool(ai_explained_map.get(decision.id))
        current = {
            "id": lesson["question_id"],
            "decision_id": decision.id,
            "skill_id": decision.skill_id,
            "skill_name": decision.skill_name,
            "context": decision.context,
            "question": decision.question,
            "explanation": "" if hide_intro else decision.explanation,
            "example": "" if hide_intro else decision.example,
            "options": [{"id": o.id, "text": o.text} for o in decision.options],
        }
    decisions_raw = plan["decisions"] if isinstance(plan, dict) and isinstance(plan.get("decisions"), list) else []
    mode = lesson.get("mode") or "lead"
    return {
        "version": 1,
        "lesson_id": lesson["lesson_id"],
        "revision": int(lesson.get("revision") or 1),
        "question_id": lesson["question_id"],
        "mode": mode,
        "status": lesson.get("status") or "awaiting_response",
        "title": plan["title"] if isinstance(plan, dict) and plan.get("title") else "Preparing your learning plan",
        "total": len(decisions_raw),
        "completed": len(resolved),
        "decisions": [
            {
                "id": item["id"],
                "component": item["component"],
                "skill_name": item["skill_name"],
                "resolution": (resolved.get(item["id"]) or {}).get("resolution"),
                "source": (resolved.get(item["id"]) or {}).get("source"),
            }
            for item in decisions_raw
        ],
        "question": current,
        "feedback": lesson.get("feedback") or "",
        "error": lesson.get("error"),
        "constraints": list(plan.get("constraints") or []) if isinstance(plan, dict) else [],
        "assumptions": list(plan.get("assumptions") or []) if isinstance(plan, dict) else [],
        "proposed_plan": (
            [{"component": item["component"], "proposal": item["default_resolution"]} for item in decisions_raw]
            if mode == "assist" and decisions_raw
            else []
        ),
    }


def lesson_brief_section(lesson: dict[str, Any] | None) -> str:
    """Render final constraints, assumptions, and resolved decisions for the runner brief."""
    if not isinstance(lesson, dict) or not isinstance(lesson.get("plan"), dict):
        return ""
    plan = lesson["plan"]
    resolved = lesson.get("resolved") or {}
    lines: list[str] = []
    constraints = [str(c).strip() for c in plan.get("constraints") or [] if str(c).strip()]
    if constraints:
        lines.append("Constraints:")
        for item in constraints:
            lines.append(f"- {item}")
    assumptions = [str(a).strip() for a in plan.get("assumptions") or [] if str(a).strip()]
    if assumptions:
        lines.append("Assumptions:")
        for item in assumptions:
            lines.append(f"- {item}")
    decisions = plan.get("decisions") or []
    if decisions:
        lines.append("Design decisions:")
        for item in decisions:
            entry = resolved.get(item["id"]) or {}
            resolution = str(entry.get("resolution") or item.get("default_resolution") or "").strip()
            source = "learner decision" if entry.get("source") == "learner" else "AI default"
            lines.append(f"- {item['component']} ({source}): {resolution}")
    return "\n".join(lines).strip()


def _record_event(lesson: dict[str, Any], event_id: str | None) -> None:
    if not event_id:
        return
    seen = list(lesson.get("event_ids") or [])
    if event_id not in seen:
        seen.append(event_id)
    if len(seen) > MAX_EVENT_IDS:
        seen = seen[-MAX_EVENT_IDS:]
    lesson["event_ids"] = seen


async def initialize_lesson(
    *,
    task_text: str,
    mode: str,
    skills_context: dict[str, Any],
    known_skill_ids: set[str],
    generate_json: GenerateJsonFn,
) -> dict[str, Any]:
    """Build initial structured lesson state for Assist or You Lead mode.

    On generation failure, returns a recoverable lesson with status='error'.
    """
    normalized_mode = "assist" if mode == "assist" else "lead"
    lesson: dict[str, Any] = {
        "version": 1,
        "lesson_id": str(uuid4()),
        "revision": 1,
        "question_id": str(uuid4()),
        "mode": normalized_mode,
        "status": "awaiting_response",
        "plan": None,
        "resolved": {},
        "assisted": {},
        "attempts": {},
        "ai_explained": {},
        "contributions": {},
        "known_skills": {},
        "event_ids": [],
        "feedback": "",
        "error": None,
    }
    try:
        plan = await build_plan(generate_json, task_text, skills_context)
        lesson["plan"] = plan.model_dump()
        for decision in plan.decisions:
            is_known = decision.skill_id in known_skill_ids
            lesson["known_skills"][decision.skill_id] = is_known
            if not is_known:
                lesson["assisted"][decision.id] = True
        if normalized_mode == "assist":
            gaps = [d.id for d in plan.decisions if not lesson["known_skills"].get(d.skill_id)][:2]
            selected = set(gaps or [plan.decisions[0].id])
            for decision in plan.decisions:
                lesson["assisted"][decision.id] = True
                if decision.id not in selected:
                    lesson["resolved"][decision.id] = {
                        "resolution": decision.default_resolution,
                        "source": "ai",
                    }
    except TeachingError as exc:
        lesson["status"] = "error"
        lesson["error"] = str(exc)
    return lesson


def _copy_lesson(lesson: dict[str, Any]) -> dict[str, Any]:
    import copy

    return copy.deepcopy(lesson)


async def apply_lesson_action(
    lesson: dict[str, Any],
    *,
    task_text: str,
    text: str,
    action: str,
    option_id: str | None,
    question_id: str | None,
    revision: int | None,
    event_id: str | None,
    generate_json: GenerateJsonFn,
    assess_response: AssessResponseFn,
    skills_context: dict[str, Any],
    known_skill_ids: set[str],
) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    """Process one teaching interaction turn.

    Returns (updated_lesson, status, evidence_event_or_none).
    status is one of: 'advanced', 'released', 'duplicate', 'stale', 'error'.
    evidence_event is populated ONLY when the learner actively answered a decision.
    """
    current = _copy_lesson(lesson)
    clean_action = (action or "answer").strip().lower()
    if clean_action not in VALID_ACTIONS:
        raise ValueError(f"Unsupported teaching action '{clean_action}'.")

    clean_event_id = (event_id or "").strip() or None
    if clean_event_id and clean_event_id in set(current.get("event_ids") or []):
        return current, "duplicate", None

    if clean_action == "retry":
        rebuilt = await initialize_lesson(
            task_text=task_text,
            mode=current.get("mode") or "lead",
            skills_context=skills_context,
            known_skill_ids=known_skill_ids,
            generate_json=generate_json,
        )
        _record_event(rebuilt, clean_event_id)
        if rebuilt.get("status") == "error":
            return rebuilt, "error", None
        return rebuilt, "advanced", None

    # Allow End learning (skip) even if the lesson is currently in an error state.
    if clean_action == "skip":
        skipped_events: list[dict[str, Any]] = []
        if isinstance(current.get("plan"), dict):
            resolved = current.setdefault("resolved", {})
            plan_title = str(current["plan"].get("title") or "")
            for item in current["plan"].get("decisions") or []:
                if item["id"] not in resolved:
                    resolved[item["id"]] = {
                        "resolution": item["default_resolution"],
                        "source": "ai",
                    }
                    skipped_events.append(
                        {
                            "concept_id": resolve_concept_id(item.get("skill_id", ""), item.get("skill_name", "")),
                            "skill_id": item.get("skill_id", ""),
                            "skill_name": item.get("skill_name", ""),
                            "decision_id": item["id"],
                            "task_title": plan_title,
                            "mode": current.get("mode") or "lead",
                            "attempt": max(1, int((current.get("attempts") or {}).get(item["id"]) or 1)),
                            "accepted": False,
                            "assistance_level": ASSISTANCE_AI_RESOLVED,
                            "attribution": ATTRIBUTION_AI,
                            "pending_retry": False,
                            "question": item.get("question", ""),
                            "user_answer": "[ended learning early]",
                            "objective": item.get("objective", ""),
                            "feedback": "AI completed this decision after learning was ended early.",
                        }
                    )
        current["status"] = "released"
        current["error"] = None
        current["feedback"] = "Learning ended. Only the concepts you actively answered count as practice."
        current["revision"] = int(current.get("revision") or 1) + 1
        _record_event(current, clean_event_id)
        skip_payload = {"skipped_concepts": skipped_events} if skipped_events else None
        return current, "released", skip_payload

    # Guard against stale question submissions or double-clicks.
    if question_id is not None and question_id != current.get("question_id"):
        return current, "stale", None
    if revision is not None and int(revision) != int(current.get("revision") or 1):
        return current, "stale", None

    decision = current_decision(current)
    if decision is None:
        current["status"] = "released"
        current["error"] = None
        _record_event(current, clean_event_id)
        return current, "released", None

    current["error"] = None
    current["feedback"] = ""

    clean_opt_id = (option_id or "").strip().upper() or None
    selected = next((o for o in decision.options if o.id == clean_opt_id), None) if clean_opt_id else None
    if clean_opt_id and selected is None:
        raise ValueError("Choose an option from the current question.")

    clean_text = (text or "").strip()
    accepted = False
    resolution = ""

    if clean_action in {"uncertainty", "clarification", "question_feedback"}:
        kind = clean_action
    elif selected is not None:
        kind = "valid_answer" if selected.acceptable else "incorrect_answer"
        accepted = selected.acceptable
        current["feedback"] = selected.feedback
        resolution = selected.text
    else:
        if not clean_text:
            raise ValueError("Pick an option or enter your answer.")
        assessment = await assess_response(task_text, decision.model_dump(), clean_text)
        kind = str(assessment.get("kind") or "uncertain")
        if kind == "uncertain":
            raise TeachingError(
                "Could not reliably assess this response. Retry or ask for an explanation; no credit was awarded."
            )
        accepted = kind == "valid_answer"
        try:
            fb_raw = await generate_json(
                TeachingFeedback,
                FEEDBACK_INSTRUCTIONS,
                {
                    "task": task_text,
                    "decision": decision.model_dump(),
                    "answer": clean_text,
                    "assessment": assessment,
                },
            )
            feedback_obj = TeachingFeedback.model_validate(fb_raw)
        except Exception as exc:
            raise TeachingError("Could not generate feedback for your answer. Please retry.") from exc
        current["feedback"] = feedback_obj.explanation
        resolution = feedback_obj.resolution
        if accepted and not resolution.strip():
            raise TeachingError("The answer could not be converted into a validated decision. Please retry.")

    evidence_event: dict[str, Any] | None = None

    if kind in {"uncertainty", "clarification", "question_feedback"}:
        current.setdefault("assisted", {})[decision.id] = True
        if kind in {"uncertainty", "clarification"}:
            current.setdefault("ai_explained", {})[decision.id] = True
            concept_id = resolve_concept_id(decision.skill_id, decision.skill_name)
            plan_title = str((current.get("plan") or {}).get("title") or "")
            evidence_event = {
                "skill_id": decision.skill_id,
                "concept_id": concept_id,
                "skill_name": decision.skill_name,
                "decision_id": decision.id,
                "task_title": plan_title,
                "mode": current.get("mode") or "lead",
                "attempt": int((current.get("attempts") or {}).get(decision.id) or 0),
                "accepted": False,
                "assisted": True,
                "assistance_level": ASSISTANCE_EXPLANATION,
                "attribution": ATTRIBUTION_AI,
                "pending_retry": False,
                "skip_legacy_evidence": True,
                "outcome": "needs_practice",
                "score": 0.0,
                "hints": 1,
                "note": f"teaching_{kind}",
                "question": decision.question,
                "user_answer": clean_text or f"[{kind}]",
                "objective": decision.objective,
                "feedback": f"Requested concept explanation ({kind}) before answering.",
            }
        try:
            scaf_raw = await generate_json(
                TeachingScaffold,
                SCAFFOLD_INSTRUCTIONS,
                {
                    "task": task_text,
                    "decision": decision.model_dump(),
                    "request": clean_text or kind,
                },
            )
            scaffold = TeachingScaffold.model_validate(scaf_raw)
            updated_decision = TeachingDecision.model_validate({**decision.model_dump(), **scaffold.model_dump()})
            for idx, item in enumerate(current["plan"]["decisions"]):
                if item["id"] == decision.id:
                    current["plan"]["decisions"][idx] = updated_decision.model_dump()
                    break
        except Exception as exc:
            logger.warning("Teaching scaffold generation failed: %s", exc)
        if not current["feedback"]:
            current["feedback"] = "Let's work through a smaller example before deciding."
    elif kind in {"valid_answer", "incorrect_answer"}:
        attempts_map = current.setdefault("attempts", {})
        attempt_num = int(attempts_map.get(decision.id) or 0) + 1
        attempts_map[decision.id] = attempt_num
        lesson_mode = current.get("mode") or "lead"
        ai_explained_flag = bool((current.get("ai_explained") or {}).get(decision.id))
        explanation_shown = not (
            bool((current.get("known_skills") or {}).get(decision.skill_id))
            and not ai_explained_flag
        )
        assistance_level = derive_assistance_level(
            mode=lesson_mode,
            accepted=accepted,
            attempt=attempt_num,
            ai_explained=ai_explained_flag,
            explanation_shown=explanation_shown,
        )
        attribution = classify_attribution(
            mode=lesson_mode,
            accepted=accepted,
            attempt=attempt_num,
            ai_explained=ai_explained_flag,
            explanation_shown=explanation_shown,
            assistance_level=assistance_level,
        )
        concept_id = resolve_concept_id(decision.skill_id, decision.skill_name)
        plan_title = str((current.get("plan") or {}).get("title") or "")
        submitted_answer = selected.text if selected is not None else clean_text

        pending_retry = (not accepted) and attempt_num < 2
        skip_legacy = False
        if attribution == ATTRIBUTION_SOLO:
            outcome = "independent_success"
            ev_score = 1.0
            ev_hints = 0
        elif attribution == ATTRIBUTION_ASSISTED:
            outcome = "assisted_success"
            ev_score = 0.75
            ev_hints = 1
        elif attribution == ATTRIBUTION_EXPOSURE:
            outcome = "learning_exposure"
            ev_score = 0.0
            ev_hints = 1
            skip_legacy = True
        else:
            outcome = "needs_practice"
            ev_score = 0.0
            ev_hints = 2 if attempt_num >= 2 else 1

        prior = (current.get("contributions") or {}).get(decision.skill_id) or {}
        components = sorted(set(list(prior.get("components") or []) + [decision.component]))
        current.setdefault("contributions", {})[decision.skill_id] = {
            "skill_id": decision.skill_id,
            "concept_id": concept_id,
            "skill_name": decision.skill_name,
            "mode": lesson_mode,
            "components": components,
            "outcome": outcome,
            "attribution": attribution,
            "assistance_level": assistance_level,
            "attempt": attempt_num,
            "support": (
                "learning_exposure"
                if attribution == ATTRIBUTION_EXPOSURE
                else (
                    "ai_resolved"
                    if attribution == ATTRIBUTION_AI
                    else ("explanation_or_retry" if attribution == ATTRIBUTION_ASSISTED else "verification")
                )
            ),
            "summary": decision.objective,
        }
        evidence_event = {
            "skill_id": decision.skill_id,
            "concept_id": concept_id,
            "skill_name": decision.skill_name,
            "decision_id": decision.id,
            "task_title": plan_title,
            "mode": lesson_mode,
            "attempt": attempt_num,
            "accepted": accepted,
            "assisted": attribution != ATTRIBUTION_SOLO,
            "assistance_level": assistance_level,
            "attribution": attribution,
            "pending_retry": pending_retry,
            "skip_legacy_evidence": skip_legacy,
            "outcome": outcome,
            "score": ev_score,
            "hints": ev_hints,
            "note": f"teaching_{outcome}",
            "question": decision.question,
            "user_answer": submitted_answer,
            "objective": decision.objective,
            "feedback": current.get("feedback") or "",
        }
        if accepted:
            current.setdefault("resolved", {})[decision.id] = {
                "resolution": resolution,
                "source": "ai" if attribution == ATTRIBUTION_AI else "learner",
            }
        elif attempt_num >= 2:
            # Incorrect on 2nd try -> AI resolves with default resolution and attributes to AI.
            current.setdefault("resolved", {})[decision.id] = {
                "resolution": decision.default_resolution,
                "source": "ai",
            }
            if current["feedback"]:
                current["feedback"] = (
                    f"{current['feedback']} Using Kalo's fallback decision so we can keep moving: "
                    f"{decision.default_resolution}"
                )
            else:
                current["feedback"] = (
                    f"AI resolved this step after two attempts: {decision.default_resolution}"
                )
        else:
            current.setdefault("assisted", {})[decision.id] = True
    else:
        raise TeachingError("Assessment was uncertain. The question remains open; retry or ask for an explanation.")

    current["revision"] = int(current.get("revision") or 1) + 1
    current["question_id"] = str(uuid4())
    _record_event(current, clean_event_id)

    if current_decision(current) is None:
        current["status"] = "released"
        return current, "released", evidence_event

    current["status"] = "awaiting_response"
    return current, "advanced", evidence_event
