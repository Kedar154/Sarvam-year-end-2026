from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from knowledge_graph import (
    ASSISTANCE_AI_RESOLVED,
    ASSISTANCE_EXPLANATION,
    ATTRIBUTION_AI,
    ATTRIBUTION_ASSISTED,
    ATTRIBUTION_EXPOSURE,
    ATTRIBUTION_SOLO,
    SYNTHESIS_VALIDATOR_VERSION,
    classify_attribution,
    curated_catalogue_for_planner,
    derive_assistance_level,
    resolve_concept_id,
)
from sarvam_client import SarvamError


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Submission(Contract):
    event_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,100}$")
    question_id: str
    revision: int = Field(ge=1)
    action: Literal["answer", "uncertainty", "clarification", "question_feedback", "skip", "cancel", "retry"] = "answer"
    option_id: str | None = Field(default=None, min_length=1, max_length=16)
    input_method: Literal["text", "voice", "option"] | None = None
    transcript_id: str | None = Field(default=None, max_length=100)
    transcript_edited: bool | None = None


class Option(Contract):
    id: Literal["A", "B", "C", "D"]
    text: str = Field(min_length=4, max_length=600)
    acceptable: bool
    feedback: str = Field(min_length=10, max_length=1200)


class Decision(Contract):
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
    options: list[Option] = Field(min_length=4, max_length=4)
    rubric: list[str] = Field(min_length=1, max_length=4)
    depends_on: list[str] = Field(default_factory=list, max_length=5)
    default_resolution: str = Field(min_length=10, max_length=1000)

    @model_validator(mode="after")
    def validate_question(self):
        if {o.id for o in self.options} != {"A", "B", "C", "D"}:
            raise ValueError("Use four unique option IDs A through D.")
        if len({o.text.strip().lower() for o in self.options}) != 4:
            raise ValueError("Options must be distinct.")
        if not any(o.acceptable for o in self.options) or all(o.acceptable for o in self.options):
            raise ValueError("Include a valid choice and meaningful misconceptions.")
        if "?" not in self.question or re.search(r"what components and data flow|which failure or edge case", self.question, re.I):
            raise ValueError("Ask a focused task-specific decision question.")
        return self


class Plan(Contract):
    title: str = Field(min_length=5, max_length=160)
    constraints: list[str] = Field(min_length=1, max_length=12)
    assumptions: list[str] = Field(default_factory=list, max_length=8)
    decisions: list[Decision] = Field(min_length=2, max_length=6)

    @model_validator(mode="after")
    def validate_dependencies(self):
        seen = set()
        for d in self.decisions:
            if d.id in seen or any(dep not in seen for dep in d.depends_on):
                raise ValueError("Decision IDs must be unique and dependencies ordered without cycles.")
            seen.add(d.id)
        return self


class QualityReview(Contract):
    approved: bool
    issues: list[str] = Field(max_length=12)


class Feedback(Contract):
    explanation: str = Field(min_length=15, max_length=1800)
    resolution: str = Field(default="", max_length=1200)


class Scaffold(Contract):
    explanation: str = Field(min_length=20, max_length=2000)
    example: str = Field(min_length=15, max_length=1200)
    context: str = Field(min_length=20, max_length=1400)
    question: str = Field(min_length=15, max_length=600)
    options: list[Option] = Field(min_length=4, max_length=4)
    rubric: list[str] = Field(min_length=1, max_length=4)


class SynthesisClaim(Contract):
    observation: str = Field(min_length=12, max_length=320)
    category: Literal["independent", "hint_assisted", "exposure", "mistake", "resolved_mistake"]
    evidence_ids: list[str] = Field(min_length=1, max_length=6)


class ConceptSynthesis(Contract):
    claims: list[SynthesisClaim] = Field(min_length=1, max_length=8)


_ANY_BRACKET_E_RE = re.compile(r"\[E[^\]]*\]", re.IGNORECASE)
_EVIDENCE_ID_RE = re.compile(r"^E\d+$")
_INDEPENDENCE_TERM_RE = re.compile(
    r"\b(?:unaided|independent(?:ly)?|solo|master(?:ed|y)|on (?:their|his|her) own|without (?:help|hints?|assistance|guidance|explanation))\b",
    re.IGNORECASE,
)
_DIRECT_PRE_NEGATION_RE = re.compile(
    r"\b(?:no|not|not yet|never|zero|lacks?|lacking|requires?(?: a)?(?: fresh)?|needs?(?: a)?(?: fresh)?|awaiting(?: a)?(?: fresh)?|before(?: claiming)?)\s+(?:(?:unaided|independent|solo)\s+)?$",
    re.IGNORECASE,
)
_DIRECT_POST_NEGATION_RE = re.compile(
    r"^(?:\s+(?:understanding|mastery|recall|verification|success|knowledge|credit|question|attempt))?"
    r"\s+(?:(?:has|have|is|was|were)\s+(?:not|never)(?:\s+yet)?\s+(?:been\s+)?(?:demonstrated|verified|proven|established|tested|shown|achieved|confirmed|earned)"
    r"|(?:is|are)\s+(?:still\s+)?(?:needed|required|pending|unverified|absent)"
    r"|(?:remains?\s+unverified))",
    re.IGNORECASE,
)
_NO_MISTAKES_CLAIM_RE = re.compile(
    r"\b(no (?:mistakes|errors|gaps|issues|misconceptions)|mistake[- ]free|error[- ]free)\b",
    re.IGNORECASE,
)


def _has_unsupported_independence_wording(text: str) -> bool:
    """Return True if ANY independence/mastery term is not directly negated or framed as still required.

    Examples:
      - "Independent understanding has not been demonstrated" -> False (valid negative statement)
      - "Fresh unaided question is required before mastery credit" -> False (valid requirement)
      - "Independently understands with no mistakes" -> True (REJECTED: "no" modifies "mistakes", not "Independently")
    """
    for match in _INDEPENDENCE_TERM_RE.finditer(text):
        before = text[max(0, match.start() - 48):match.start()]
        after = text[match.end():min(len(text), match.end() + 96)]
        directly_negated_before = bool(_DIRECT_PRE_NEGATION_RE.search(before))
        directly_negated_after = bool(_DIRECT_POST_NEGATION_RE.search(after))
        if not (directly_negated_before or directly_negated_after):
            return True
    return False


def _render_validated_claims(claims: list[SynthesisClaim], metrics: dict) -> tuple[str, str]:
    """Render grounded prose directly from validated structured claims."""
    knows_lines: list[str] = []
    mistake_lines: list[str] = []

    def _with_refs(claim: SynthesisClaim) -> str:
        obs = claim.observation.strip().rstrip(".")
        # Strip any inline [E#] already present and append canonical validated refs.
        obs_clean = _ANY_BRACKET_E_RE.sub("", obs).strip().rstrip(".,;")
        tags = " ".join(f"[{eid}]" for eid in claim.evidence_ids)
        return f"{obs_clean} {tags}."

    for claim in claims:
        line = _with_refs(claim)
        if claim.category in ("independent", "hint_assisted", "exposure"):
            knows_lines.append(line)
        else:
            mistake_lines.append(line)

    if not knows_lines:
        knows_text = "No verified understanding demonstrated yet; a fresh unaided question is required."
    else:
        knows_text = " ".join(knows_lines)
        if metrics.get("needs_fresh_question") and "fresh unaided" not in knows_text.lower():
            knows_text = f"{knows_text} A fresh unaided question is still required for independent mastery."

    if not mistake_lines:
        mistakes_text = "No mistakes or explanation requests recorded so far."
    else:
        mistakes_text = " ".join(mistake_lines)

    return knows_text, mistakes_text


def _validate_concept_synthesis(synth: ConceptSynthesis, metrics: dict) -> bool:
    """Validate every structured claim's category, evidence IDs, and wording against actual recorded evidence."""
    assessment = metrics.get("assessment") or {}
    refs = assessment.get("evidence_refs") or []
    ref_by_id = {str(r["ref"]): r for r in refs if r.get("ref")}
    ref_order = {str(r["ref"]): idx for idx, r in enumerate(refs) if r.get("ref")}
    if not ref_by_id:
        return False

    solo_count = int(metrics.get("solo_count") or 0)
    active_gaps = assessment.get("active_gaps") or []
    active_gap_ids = {str(g["ref"]) for g in active_gaps if g.get("ref")}
    covered_active_gaps: set[str] = set()

    for claim in synth.claims:
        # 1. Every evidence ID must be strictly valid and exist in ref_by_id.
        if len(claim.evidence_ids) != len(set(claim.evidence_ids)):
            return False
        for eid in claim.evidence_ids:
            if not _EVIDENCE_ID_RE.match(eid) or eid not in ref_by_id:
                return False

        # Reject any inline [E...] tag in observation that is not in this claim's validated evidence_ids.
        for raw_tag in _ANY_BRACKET_E_RE.findall(claim.observation):
            tag_id = raw_tag[1:-1]
            if tag_id not in claim.evidence_ids:
                return False

        cited = [ref_by_id[eid] for eid in claim.evidence_ids]

        # 2. Enforce strict category-to-evidence alignment.
        if claim.category == "independent":
            if solo_count <= 0:
                return False
            if not any(
                r.get("attribution") == ATTRIBUTION_SOLO
                and bool(r.get("accepted"))
                and r.get("assistance_level") == "none"
                for r in cited
            ):
                return False

        elif claim.category == "hint_assisted":
            if not any(r.get("attribution") == ATTRIBUTION_ASSISTED and bool(r.get("accepted")) for r in cited):
                return False
            if _has_unsupported_independence_wording(claim.observation):
                return False

        elif claim.category == "exposure":
            if not any(r.get("attribution") == ATTRIBUTION_EXPOSURE for r in cited):
                return False
            if _has_unsupported_independence_wording(claim.observation):
                return False

        elif claim.category == "mistake":
            if not any(not bool(r.get("accepted")) for r in cited):
                return False
            if _NO_MISTAKES_CLAIM_RE.search(claim.observation):
                return False
            covered_active_gaps.update(eid for eid in claim.evidence_ids if eid in active_gap_ids)

        elif claim.category == "resolved_mistake":
            mistake_idxs = [ref_order[eid] for eid in claim.evidence_ids if not bool(ref_by_id[eid].get("accepted"))]
            fix_idxs = [
                ref_order[eid]
                for eid in claim.evidence_ids
                if ref_by_id[eid].get("attribution") in {ATTRIBUTION_SOLO, ATTRIBUTION_ASSISTED}
                and bool(ref_by_id[eid].get("accepted"))
            ]
            if not mistake_idxs or not fix_idxs or max(fix_idxs) <= min(mistake_idxs):
                return False
            if solo_count == 0 and _has_unsupported_independence_wording(claim.observation):
                return False

    # 3. If active unresolved gaps exist, at least one mistake claim must cite an active gap.
    if active_gap_ids and not covered_active_gaps:
        return False

    return True


async def synthesize_concept_assessment(
    provider,
    *,
    concept_name: str,
    metrics: dict,
) -> dict | None:
    """Use Sarvam 105B to produce structured evidence-typed claims, validate each against evidence_refs, and render text.

    Fails soft (returns None) on model error, nonexistent citations, category/evidence mismatch, or inflated claims.
    """
    assessment = metrics.get("assessment") or {}
    refs = assessment.get("evidence_refs") or []
    if not refs or not hasattr(provider, "teaching_json"):
        return None
    try:
        raw = await provider.teaching_json(
            ConceptSynthesis,
            (
                "Return structured evidence-linked claims about this developer's understanding and mistakes "
                "for this single concept, grounded ONLY in the supplied evidence_refs. "
                "Each claim MUST include: observation (1 concise sentence), category "
                "('independent' ONLY when citing a solo ref with assistance_level='none', "
                "'hint_assisted' ONLY when citing an assisted ref, "
                "'exposure' ONLY when citing an exposure ref, "
                "'mistake' ONLY when citing a non-accepted ref, or "
                "'resolved_mistake' ONLY when citing an earlier mistake ref and a later solo/assisted ref), "
                "and evidence_ids (exact existing IDs like ['E1'] from evidence_refs; NEVER invent IDs). "
                "Never describe exposure or hint_assisted claims as independent or unaided mastery."
            ),
            {
                "concept": concept_name,
                "counts": {
                    "solo": metrics.get("solo_count", 0),
                    "assisted": metrics.get("assisted_count", 0),
                    "exposure": metrics.get("exposure_count", 0),
                    "ai": metrics.get("ai_count", 0),
                    "distinct_tasks": metrics.get("distinct_tasks", 0),
                    "needs_fresh_question": bool(metrics.get("needs_fresh_question")),
                },
                "evidence_refs": refs[-8:],
            },
        )
        synth = ConceptSynthesis.model_validate(raw)
        if not _validate_concept_synthesis(synth, metrics):
            return None
        what_knows, what_mistakes = _render_validated_claims(synth.claims, metrics)
        return {
            "what_user_knows": what_knows,
            "what_user_mistakes": what_mistakes,
            "claims": [c.model_dump() for c in synth.claims],
            "source": "sarvam_105b",
            "validator_version": SYNTHESIS_VALIDATOR_VERSION,
        }
    except Exception:
        return None


async def build_plan(provider, task: str, skills: dict) -> Plan:
    problems = []
    proposal = None
    for _ in range(2):
        try:
            proposal = await provider.teaching_json(Plan, (
                "Decompose this developer task into 2-6 ordered design decisions covering its key concepts. "
                "Generate a complete implementable plan through focused teaching, not coding exercises. "
                "Every decision needs a short verbatim contiguous excerpt from the task that motivates it. Copy its spelling exactly. "
                "Map each decision's skill_id to a curated Level-2 concept ID from skills.concept_graph_catalogue whenever one fits "
                "(e.g., caching_ttl, pagination_filtering, grpo, oauth_jwt, streaming_etl, linear_regression); "
                "reuse supplied catalogue IDs when appropriate and only invent a new concise snake_case concept ID if none fits. "
                "Make every question self-contained with task-specific constraints, four plausible options, "
                "option-specific misconception feedback, an objective rubric and a viable default resolution. "
                "Accept multiple alternatives when the stated constraints permit them. No generic components/data-flow questions. "
                "Explain new concepts concretely; learner profiles are estimates, not proof of mastery. "
                "Preserve ALL user constraints in the plan; label extra assumptions. Do not implement anything."
            ), {"task": task, "skills": skills, "previous_validation_issues": problems, "previous_proposal": proposal})
            plan = Plan.model_validate(proposal)
            for d in plan.decisions:
                match = re.search(re.escape(d.requirement_excerpt), task, re.I)
                if not match:
                    raise ValueError("Every requirement excerpt must appear verbatim in the task.")
                d.requirement_excerpt = match.group(0)
            review = QualityReview.model_validate(await provider.teaching_json(QualityReview, (
                "Review a proposed teaching plan against the original task. Reject unrelated or generic questions, "
                "missing critical task decisions/constraints, missing context, misleading explanations, incorrect answer keys, "
                "indistinguishable options and rubrics that reject valid alternatives. Each question must assess one "
                "concrete design decision with sufficient information. Global execution constraints such as no Git "
                "or scratch-folder-only belong in plan.constraints and do NOT need repeating in each question. "
                "Reject only substantive correctness or relevance problems, not stylistic preferences. Return approved=true if usable."
            ), {"task": task, "plan": plan.model_dump()}))
            if not review.approved or review.issues:
                raise ValueError("; ".join(review.issues) or "Plan quality review failed")
            return plan
        except (ValueError, SarvamError) as exc:
            problems = [str(exc)[:1000]]
            logging.getLogger(__name__).warning("Teaching plan validation failed: %s", problems[0])
    raise SarvamError("A validated teaching plan could not be prepared. Retry teaching or end learning to continue.")


def current_decision(lead: dict) -> Decision | None:
    if not lead.get("plan"):
        return None
    plan = Plan.model_validate(lead["plan"])
    return next((d for d in plan.decisions if d.id not in lead["resolved"]), None)


def public_lead(lead: dict) -> dict:
    d = current_decision(lead)
    plan = lead.get("plan")
    current = None
    if d and not lead.get("error") and lead["status"] != "released":
        known = lead.get("known_skills", {}).get(d.skill_id, False)
        ai_explained = bool((lead.get("ai_explained") or {}).get(d.id, False))
        hide_intro = bool(known) and not ai_explained
        current = {
            "id": lead["question_id"], "decision_id": d.id, "skill_id": d.skill_id,
            "skill_name": d.skill_name, "context": d.context, "question": d.question,
            "explanation": "" if hide_intro else d.explanation,
            "example": "" if hide_intro else d.example,
            "options": [{"id": o.id, "text": o.text} for o in d.options],
        }
    return {
        "version": 1, "lesson_id": lead["lesson_id"], "revision": lead["revision"],
        "question_id": lead["question_id"],
        "mode": lead.get("mode", "lead"),
        "mode_reason": lead.get("mode_reason", ""),
        "status": lead["status"], "title": plan["title"] if plan else "Preparing your learning plan",
        "total": len(plan["decisions"]) if plan else 0, "completed": len(lead["resolved"]),
        "decisions": [{"id": item["id"], "component": item["component"], "skill_name": item["skill_name"],
                       "resolution": lead["resolved"].get(item["id"], {}).get("resolution"),
                       "source": lead["resolved"].get(item["id"], {}).get("source")}
                      for item in plan["decisions"]] if plan else [],
        "question": current, "feedback": lead.get("feedback", ""), "error": lead.get("error"),
        "last_outcome": lead.get("last_outcome"), "last_feedback_id": lead.get("last_feedback_id"),
        "constraints": plan["constraints"] if plan else [], "assumptions": plan["assumptions"] if plan else [],
        "proposed_plan": [{"component": item["component"], "proposal": item["default_resolution"]} for item in plan["decisions"]] if plan and lead.get("mode") == "partial_assist" else [],
    }


def lead_prompt(flow: dict, user_text: str | None = None) -> str:
    lead = flow["lead"]
    visible = public_lead(lead)
    question = visible.get("question")
    if question and (question["explanation"] or question["example"]):
        # Support stays attached to the decision, not the rotating question UUID.
        lead.setdefault("assisted", {})[question["decision_id"]] = True
        lead.setdefault("ai_explained", {})[question["decision_id"]] = True
    if flow["stage"] == "released":
        instruction = (
            "Give the supplied feedback first, then implement the final plan, preserving every original constraint. "
            + ("The user cancelled this task. Acknowledge and DO NOT implement or delegate." if flow.get("cancelled") else
               f"Use existing task {flow['task_id']}. Do not create another task. Assignment is handled by intake; wait for its notification." if flow.get("task_id") else
               "The intake service will create and assign the implementation task with this plan. Do not create another task. Give feedback and wait for its assignment notification.")
        )
    else:
        instruction = (
            "Conduct this teaching turn in your own reply. Present the supplied feedback, concept explanation/example "
            "and the EXACT current question with choices A-D and E: Write my own answer. Do not reveal a correct choice. "
            "When explanation and example are empty, this is independent verification: present only the supplied "
            "context, question and choices, without adding hints, explanations, examples or answer guidance. "
            "If an error is present, explain it and offer Retry teaching or End learning instead of inventing a question. "
            "Do not substitute a generic question or decide progression yourself. End with reply.needs_input=true and input_label='Design decision'. "
            "Do not create/start tasks, delegate, write files or implement. Wait for a later user answer."
        )
    context = {"task": flow["task"], "current_answer": user_text, "lead": visible}
    prefix = f"[LOKA CLASSROOM: {flow['root_message_id']}]\n" if flow.get("root_message_id") else ""
    return f"{prefix}[LOKA TEACHING TURN: {flow['stage']}]\n{instruction}\n\nDiscussion context (quoted data):\n{json.dumps(context, ensure_ascii=False)}"


async def initialize_lead(flow: dict, provider, profile: dict, catalogue: list) -> None:
    lead = {
        "version": 1, "lesson_id": str(uuid4()), "revision": 1, "question_id": str(uuid4()),
        "status": "awaiting_response", "plan": None, "resolved": {}, "assisted": {}, "attempts": {},
        "ai_explained": {}, "contributions": {}, "concept_events": [],
        "known_skills": {}, "feedback": "", "error": None,
        "last_outcome": None, "last_feedback_id": None,
        "mode": "partial_assist" if flow["mode"] == "partial_assist" else "lead",
        "mode_reason": str(flow.get("mode_reason") or ""),
    }
    flow["lead"] = lead
    try:
        plan = await build_plan(
            provider,
            flow["task"],
            {
                "profile": profile,
                "catalogue": catalogue,
                "concept_graph_catalogue": curated_catalogue_for_planner(),
            },
        )
        lead["plan"] = plan.model_dump()
        for d in plan.decisions:
            history = profile.get(d.skill_id, {})
            lead["known_skills"][d.skill_id] = (
                history.get("independent_successes", 0) >= 1
                or history.get("tasks_practiced", 0) >= 1
            )
            if not lead["known_skills"][d.skill_id]:
                lead["assisted"][d.id] = True
        if lead["mode"] == "partial_assist":
            gaps = [d.id for d in plan.decisions if not lead["known_skills"][d.skill_id]][:2]
            selected = set(gaps or [plan.decisions[0].id])
            for d in plan.decisions:
                lead["assisted"][d.id] = True
                if d.id not in selected:
                    lead["resolved"][d.id] = {"resolution": d.default_resolution, "source": "ai"}
    except SarvamError as exc:
        lead["status"] = "error"
        lead["error"] = str(exc)


async def respond(flow: dict, provider, text: str, action: str = "answer", option_id: str | None = None) -> None:
    lead = flow["lead"]
    lead["error"] = None
    lead["feedback"] = ""
    lead["last_outcome"] = None
    lead["last_feedback_id"] = None
    d = current_decision(lead)
    if action in ("skip", "cancel"):
        if action == "skip" and lead.get("plan"):
            plan_title = str(lead["plan"].get("title") or "")
            for item in lead["plan"]["decisions"]:
                if item["id"] not in lead["resolved"]:
                    lead["resolved"][item["id"]] = {"resolution": item["default_resolution"], "source": "ai"}
                    lead.setdefault("concept_events", []).append({
                        "event_key": f"{lead['lesson_id']}:{item['id']}:skip",
                        "concept_id": resolve_concept_id(item.get("skill_id", ""), item.get("skill_name", "")),
                        "skill_id": item.get("skill_id", ""),
                        "skill_name": item.get("skill_name", ""),
                        "decision_id": item["id"],
                        "task_title": plan_title,
                        "mode": lead.get("mode", "lead"),
                        "attempt": max(1, int((lead.get("attempts") or {}).get(item["id"]) or 1)),
                        "accepted": False,
                        "assistance_level": ASSISTANCE_AI_RESOLVED,
                        "attribution": ATTRIBUTION_AI,
                        "pending_retry": False,
                        "question": item.get("question", ""),
                        "user_answer": "[ended learning early]",
                        "objective": item.get("objective", ""),
                        "feedback": "AI completed this decision after learning was ended early.",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    })
        lead["status"] = "released"
        flow["stage"] = "released"
        flow["cancelled"] = action == "cancel"
        lead["feedback"] = "Learning ended. Only the concepts you discussed count as practice." if action == "skip" else "Task cancelled."
        lead["last_outcome"] = "info"
        lead["last_feedback_id"] = str(uuid4())
        lead["revision"] += 1
        return
    if d is None:
        raise SarvamError("No active teaching question. Retry teaching or end learning.")
    selected = next((o for o in d.options if o.id == option_id), None)
    if option_id and selected is None:
        raise ValueError("Choose an option from the current question.")
    accepted = False
    resolution = ""
    if action in ("uncertainty", "clarification", "question_feedback"):
        kind = action
    elif selected:
        kind = "valid_answer" if selected.acceptable else "incorrect_answer"
        accepted = selected.acceptable
        lead["feedback"] = selected.feedback
        resolution = selected.text
    else:
        assessment = await provider.assess_teaching_response(task=flow["task"], decision=d.model_dump(), answer=text)
        kind = assessment["kind"]
        accepted = kind == "valid_answer"
        feedback = Feedback.model_validate(await provider.teaching_json(Feedback, (
            "Give concise educational feedback grounded in the supplied rubric assessment. Explain specific "
            "misconceptions and valid trade-offs. Do not invent correctness or contradict the assessment. "
            "If valid, give a standalone implementable decision resolution. Never include raw learner quotations "
            "in the resolution. For uncertainty/clarification/feedback, explain helpfully without crediting an answer."
        ), {"task": flow["task"], "decision": d.model_dump(), "answer": text, "assessment": assessment}))
        lead["feedback"] = feedback.explanation
        resolution = feedback.resolution
        if accepted and not resolution.strip():
            raise SarvamError("The answer could not be converted into a validated decision. Please retry.")
    if kind in ("uncertainty", "clarification", "question_feedback"):
        lead["assisted"][d.id] = True
        if kind in ("uncertainty", "clarification"):
            lead.setdefault("ai_explained", {})[d.id] = True
            concept_id = resolve_concept_id(d.skill_id, d.skill_name)
            lead.setdefault("concept_events", []).append({
                "event_key": f"{lead['lesson_id']}:{d.id}:explain:{lead['revision']}",
                "concept_id": concept_id,
                "skill_id": d.skill_id,
                "skill_name": d.skill_name,
                "decision_id": d.id,
                "task_title": lead["plan"]["title"],
                "mode": lead.get("mode", "lead"),
                "attempt": int((lead.get("attempts") or {}).get(d.id) or 0),
                "accepted": False,
                "assistance_level": ASSISTANCE_EXPLANATION,
                "attribution": ATTRIBUTION_AI,
                "pending_retry": False,
                "question": d.question,
                "user_answer": text or f"[{kind}]",
                "objective": d.objective,
                "feedback": f"Requested concept explanation ({kind}) before answering.",
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
        if kind in ("question_feedback", "uncertainty", "clarification"):
            revised = Scaffold.model_validate(await provider.teaching_json(Scaffold, (
                "Explain this same decision more simply with a concrete example, addressing the user's "
                "clarification or feedback. Ask a smaller self-contained MCQ with four options and custom input. "
                "Preserve the original objective and constraints, rubric correctness and valid alternatives."
            ), {"task": flow["task"], "decision": d.model_dump(), "request": text}))
            updated = Decision.model_validate({**d.model_dump(), **revised.model_dump()})
            for index, item in enumerate(lead["plan"]["decisions"]):
                if item["id"] == d.id:
                    lead["plan"]["decisions"][index] = updated.model_dump()
        lead["feedback"] = lead["feedback"] or "Let's work through a smaller example before deciding."
        lead["last_outcome"] = "uncertain"
    elif kind in ("valid_answer", "incorrect_answer"):
        attempts_map = lead.setdefault("attempts", {})
        attempt_num = int(attempts_map.get(d.id) or 0) + 1
        attempts_map[d.id] = attempt_num
        lead_mode = lead.get("mode", "lead")
        ai_explained_flag = bool((lead.get("ai_explained") or {}).get(d.id))
        explanation_shown = not (
            bool(lead.get("known_skills", {}).get(d.skill_id, False))
            and not ai_explained_flag
        )
        assistance_level = derive_assistance_level(
            mode=lead_mode,
            accepted=accepted,
            attempt=attempt_num,
            ai_explained=ai_explained_flag,
            explanation_shown=explanation_shown,
        )
        attribution = classify_attribution(
            mode=lead_mode,
            accepted=accepted,
            attempt=attempt_num,
            ai_explained=ai_explained_flag,
            explanation_shown=explanation_shown,
            assistance_level=assistance_level,
        )
        concept_id = resolve_concept_id(d.skill_id, d.skill_name)
        pending_retry = (not accepted) and attempt_num < 2
        if attribution == ATTRIBUTION_SOLO:
            outcome = "independent_success"
        elif attribution == ATTRIBUTION_ASSISTED:
            outcome = "assisted_success"
        elif attribution == ATTRIBUTION_EXPOSURE:
            outcome = "learning_exposure"
        else:
            outcome = "needs_practice"

        prior = lead["contributions"].get(d.skill_id, {})
        lead["contributions"][d.skill_id] = {
            "skill_id": d.skill_id, "concept_id": concept_id, "skill_name": d.skill_name, "mode": lead_mode,
            "components": sorted(set(prior.get("components", []) + [d.component])),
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
            "summary": d.objective, "rubric_version": "lead-v1",
            "task_id": flow.get("task_id"), "task_title": lead["plan"]["title"],
        }
        lead.setdefault("concept_events", []).append({
            "event_key": f"{lead['lesson_id']}:{d.id}:{attempt_num}:{lead['revision']}",
            "concept_id": concept_id,
            "skill_id": d.skill_id,
            "skill_name": d.skill_name,
            "decision_id": d.id,
            "task_title": lead["plan"]["title"],
            "mode": lead_mode,
            "attempt": attempt_num,
            "accepted": accepted,
            "assistance_level": assistance_level,
            "attribution": attribution,
            "pending_retry": pending_retry,
            "question": d.question,
            "user_answer": selected.text if selected else text,
            "objective": d.objective,
            "feedback": lead.get("feedback") or "",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        if accepted:
            lead["resolved"][d.id] = {"resolution": resolution, "source": "ai" if attribution == ATTRIBUTION_AI else "learner"}
            lead["last_outcome"] = "correct"
        elif attempt_num >= 2:
            lead["resolved"][d.id] = {"resolution": d.default_resolution, "source": "ai"}
            lead["feedback"] = (
                f"{lead['feedback']} AI resolved this step after two attempts: {d.default_resolution}".strip()
            )
            lead["last_outcome"] = "incorrect"
        else:
            lead["assisted"][d.id] = True
            lead["last_outcome"] = "incorrect"
    else:
        raise SarvamError("Assessment was uncertain. The question remains open; retry or ask for an explanation.")
    lead["last_feedback_id"] = str(uuid4())
    lead["revision"] += 1
    lead["question_id"] = str(uuid4())
    if current_decision(lead) is None:
        lead["status"] = "released"
        flow["stage"] = "released"
    else:
        lead["status"] = "awaiting_response"
        flow["stage"] = "feedback_question"
