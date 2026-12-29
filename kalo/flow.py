"""Task flow state machine, reason templates, brief builder, and sample profiles."""
from __future__ import annotations

import asyncio
import math
import uuid
from collections.abc import Callable
from typing import Any
from weakref import WeakValueDictionary

from config import Settings, get_settings
from engine.risk import combine_risk
from engine.rules import RUSTY_AFTER_DAYS, Task as RuleTask, decide
from engine.skills import SELF_RATING
from engine.store import Store, format_utc
from engine import teaching as teaching_engine
from engine.knowledge_graph import (
    CONCEPT_NODES,
    build_knowledge_graph_payload,
    curated_catalogue_for_planner,
    infer_parent_subtopic,
    resolve_concept_id,
)
from runners import Runner, get_runner
from sarvam import chat as sarvam_chat
from sarvam import prism as sarvam_prism

SKILL_LABELS: dict[str, str] = {
    "sql": "SQL",
    "db_migrations": "DB Migrations",
    "async_concurrency": "Async & Concurrency",
    "rest_api": "REST API",
    "auth_security": "Auth & Security",
    "testing": "Testing",
    "debugging": "Debugging",
    "regex_parsing": "Regex & Parsing",
    "frontend_state": "Frontend State",
    "css_layout": "CSS & Layout",
    "caching": "Caching",
    "queues": "Queues",
    "deployment_ci": "Deployment & CI",
    "data_processing": "Data Processing",
    "system_design": "System Design",
    "error_handling": "Error Handling",
    "other": "Other",
}

SKILL_ORDER: list[str] = [k for k in SKILL_LABELS if k != "other"]

DESIGN_KEYS: list[str] = ["main_parts", "data_flow", "edge_case", "done_criteria"]

VALID_MODES = {"direct", "assist", "lead"}
PRE_RUN_STATES = {"new", "needs_skill", "needs_level", "decided", "collecting", "ready", "failed"}

MAX_PUBLIC_TASKS_PER_USER = 20
MAX_PUBLIC_TASKS_TOTAL = 300
MAX_PUBLIC_TEXT_CHARS = 500
MAX_PUBLIC_TASKS_PER_IP = 60
MAX_ANSWER_CHARS = 4000
MAX_DESIGN_CHARS = 8000

MODE_LABELS = {
    "direct": "Direct",
    "assist": "Assist",
    "lead": "You lead",
}

PROFILE_LABELS = {
    "beginner": "Sample profile: Beginner (simulated)",
    "rusty_expert": "Sample profile: Rusty Expert (simulated)",
    "reset": "Default profile (cleared)",
}

PROFILE_SEEDS: dict[str, list[dict[str, Any]]] = {
    "beginner": [
        # caching: score ~25, conf ~0.52, days_since 1.0 -> 1h=direct, 144h=lead
        {"skill": "caching", "kind": "self_rating", "result": 0.2, "age_days": 5},
        {"skill": "caching", "kind": "explain", "result": 0.26, "age_days": 4},
        {"skill": "caching", "kind": "explain", "result": 0.26, "age_days": 3},
        {"skill": "caching", "kind": "explain", "result": 0.26, "age_days": 2},
        {"skill": "caching", "kind": "explain", "result": 0.26, "age_days": 1},
        # rest_api: score ~55, conf ~0.52, days_since 1.0 -> 144h=assist
        {"skill": "rest_api", "kind": "self_rating", "result": 0.5, "age_days": 5},
        {"skill": "rest_api", "kind": "explain", "result": 0.56, "age_days": 4},
        {"skill": "rest_api", "kind": "explain", "result": 0.56, "age_days": 3},
        {"skill": "rest_api", "kind": "explain", "result": 0.56, "age_days": 2},
        {"skill": "rest_api", "kind": "explain", "result": 0.56, "age_days": 1},
        # testing: score ~82, conf ~0.52, days_since 1.0 -> 144h=direct (strong)
        {"skill": "testing", "kind": "self_rating", "result": 0.8, "age_days": 5},
        {"skill": "testing", "kind": "explain", "result": 0.83, "age_days": 4},
        {"skill": "testing", "kind": "explain", "result": 0.83, "age_days": 3},
        {"skill": "testing", "kind": "explain", "result": 0.83, "age_days": 2},
        {"skill": "testing", "kind": "explain", "result": 0.83, "age_days": 1},
        # sql: intentionally empty -> triggers needs_self_rating + ask_level
    ],
    "rusty_expert": [
        # caching: score ~85, conf > 0.40, days_since 40.0 -> rusty -> 144h=assist
        {"skill": "caching", "kind": "self_rating", "result": 0.8, "age_days": 48},
        {"skill": "caching", "kind": "explain", "result": 0.86, "age_days": 46},
        {"skill": "caching", "kind": "explain", "result": 0.86, "age_days": 45},
        {"skill": "caching", "kind": "explain", "result": 0.86, "age_days": 44},
        {"skill": "caching", "kind": "explain", "result": 0.86, "age_days": 42},
        {"skill": "caching", "kind": "explain", "result": 0.86, "age_days": 41},
        {"skill": "caching", "kind": "explain", "result": 0.86, "age_days": 40},
        # sql: score ~85, conf ~0.52, days_since 2.0 -> 144h=direct
        {"skill": "sql", "kind": "self_rating", "result": 0.8, "age_days": 6},
        {"skill": "sql", "kind": "explain", "result": 0.86, "age_days": 5},
        {"skill": "sql", "kind": "explain", "result": 0.86, "age_days": 4},
        {"skill": "sql", "kind": "explain", "result": 0.86, "age_days": 3},
        {"skill": "sql", "kind": "explain", "result": 0.86, "age_days": 2},
        # regex_parsing: score ~22, conf ~0.52, days_since 1.0 -> 144h=lead
        {"skill": "regex_parsing", "kind": "self_rating", "result": 0.2, "age_days": 5},
        {"skill": "regex_parsing", "kind": "explain", "result": 0.22, "age_days": 4},
        {"skill": "regex_parsing", "kind": "explain", "result": 0.22, "age_days": 3},
        {"skill": "regex_parsing", "kind": "explain", "result": 0.22, "age_days": 2},
        {"skill": "regex_parsing", "kind": "explain", "result": 0.22, "age_days": 1},
    ],
    "reset": [],
}

LEVEL_FALLBACKS: dict[str, tuple[str, str]] = {
    "caching": (
        "When would you invalidate a cache entry after data changes?",
        "Invalidate or update the cache on write so reads do not stay stale.",
    ),
    "sql": (
        "Why can adding an index speed up reads while slowing down writes?",
        "Indexes avoid full table scans on reads but must be updated on each write.",
    ),
    "rest_api": (
        "When should an HTTP endpoint return 404 instead of 400?",
        "Use 400 for invalid client input and 404 when the requested resource does not exist.",
    ),
}

UNSCORED_NOTICE = "Answer saved, could not score automatically."
AGENT_APPROVAL_NOTICE = (
    "Saved in Kalo only. Kalo cannot approve or reject work inside your agent, "
    "so open the task there and do the same."
)
PRISM_UNAVAILABLE_NOTICE = "Prism unavailable, please pick the skill below."


class FlowError(Exception):
    """Structured error raised by FlowService for API translation."""

    def __init__(self, message: str, code: str = "bad_request", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def skill_label(skill_id: str | None) -> str:
    if not skill_id:
        return "Other"
    return SKILL_LABELS.get(skill_id, skill_id.replace("_", " ").title())


def format_time(hours_left: float | None) -> str:
    if hours_left is None:
        return "unknown"
    h = float(hours_left)
    if h <= 0:
        return "0 minutes"
    if h < 1.0:
        mins = max(1, int(round(h * 60)))
        return "1 minute" if mins == 1 else f"{mins} minutes"
    if h == 1.0:
        return "1 hour"
    if h < 48.0:
        rounded = int(h) if h.is_integer() else round(h, 1)
        return f"{rounded} hours"
    days = h / 24.0
    if abs(days - round(days)) < 0.05:
        d = int(round(days))
        return "1 day" if d == 1 else f"{d} days"
    return f"{round(days, 1)} days"


def format_reason(
    rule: str,
    *,
    skill: str | None,
    hours_left: float | None,
    risk_reason: str | None,
    days_since: float | None,
    score: float | None = None,
) -> str:
    label = skill_label(skill)
    rusty = days_since is not None and days_since > RUSTY_AFTER_DAYS
    if rule == "override":
        return "You asked me to just do it."
    if rule == "high_risk":
        reason = risk_reason or "high risk"
        return f"A mistake here is costly ({reason}), so I'll do it and you approve."
    if rule == "urgent":
        if hours_left is None:
            return "No deadline is set, so I'll treat it as urgent."
        if hours_left <= 0:
            return "The deadline is here, so I'll do it."
        return f"It's due in {format_time(hours_left)}, so I'll do it."
    if rule == "risk_unknown":
        return (
            "I couldn't check how risky this is, so I'll do it and you approve. "
            "Mark it as normal risk if a mistake would be easy to undo."
        )
    if rule == "not_kept":
        return f"You're not trying to keep {label}."
    if rule == "strong":
        return f"You're already strong at {label}."
    if rule == "learn":
        return f"{label} is new to you, the risk is low and you have {format_time(hours_left)}."
    if rule == "practise":
        if rusty and days_since is not None:
            days = int(round(days_since))
            return f"You haven't done {label} yourself in {days} days."
        if score is not None and score < 40:
            return (
                f"{label} is new to you, but you only have {format_time(hours_left)}. "
                "You make the key decisions and I'll do the rest."
            )
        return f"You know some {label}. You make the key decisions and I'll do the rest."
    if rule == "skipped_question":
        return "You skipped the check, so I'll do it."
    if rule == "unsure_skill":
        return "I'm not sure which skill this task tests. Pick one to continue."
    if rule == "low_confidence":
        return f"I'm still learning your level in {label}. One quick check helps calibrate this."
    return "I'll adjust how much you do based on your skill and deadline."


def _format_top_skills(raw: list[tuple[str, float]] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    formatted: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            sid = str(item.get("skill") or "")
            prob = float(item.get("probability") or 0.0)
        else:
            sid, prob = str(item[0]), float(item[1])
        if sid in SKILL_LABELS and sid != "other":
            formatted.append({"skill": sid, "label": skill_label(sid), "probability": round(prob, 4)})
    return formatted[:3]


def _append_dialogue(
    dialogue: list[dict[str, Any]],
    role: str,
    kind: str,
    text: str,
    *,
    score: float | None = None,
) -> list[dict[str, Any]]:
    out = list(dialogue or [])
    out.append(
        {
            "role": role,
            "kind": kind,
            "text": text,
            "score": score,
            "created_at": format_utc(),
        }
    )
    return out


def build_brief(
    mode: str,
    task_text: str,
    *,
    design_text: str = "",
    decision_text: str = "",
    lesson_section: str = "",
    high_risk: bool = False,
) -> str:
    done_line = "Finish by running the relevant tests and listing what you ran and the result. Never merge."
    risk_line = "\nDo not deploy. Leave the change for the user to approve." if high_risk else ""
    structured_block = f"\n\n{lesson_section.strip()}" if lesson_section and lesson_section.strip() else ""

    if mode == "lead":
        design_block = design_text.strip() or "(User requested Kalo to fill the remaining gaps.)"
        if structured_block:
            return (
                "[KALO MODE: YOU LEAD]\n"
                f"Task: {task_text}\n"
                "The user worked through the teaching plan below. Implement it faithfully and preserve all stated constraints.\n"
                "Items marked 'AI default' were filled when learning ended or were not answered by the learner."
                f"{structured_block}\n\n"
                "Done means:\n"
                "Follow the constraints and decisions above and verify the change.\n\n"
                f"{done_line}{risk_line}"
            )
        return (
            "[KALO MODE: YOU LEAD]\n"
            f"Task: {task_text}\n"
            "The user designed this. Build exactly this design. Do not add features or swap the approach.\n"
            "If the design cannot work, stop and say why instead of replacing it.\n\n"
            "User's design:\n"
            f"{design_block}\n\n"
            "Done means:\n"
            "Follow the verification steps in the design.\n\n"
            f"{done_line}{risk_line}"
        )

    if mode == "assist":
        if structured_block:
            return (
                "[KALO MODE: ASSIST]\n"
                f"Task: {task_text}\n"
                "Follow the agreed plan below, keeping learner decisions and AI defaults distinct."
                f"{structured_block}\n\n"
                "Done means:\n"
                "Implement the task respecting the learner's decisions and constraints.\n\n"
                f"{done_line}{risk_line}"
            )
        decision_block = decision_text.strip() or "(No decision specified; use the simplest clear approach.)"
        return (
            "[KALO MODE: ASSIST]\n"
            f"Task: {task_text}\n"
            f"Key decisions made by the user: {decision_block}\n\n"
            "Done means:\n"
            "Implement the task respecting the user's decision.\n\n"
            f"{done_line}{risk_line}"
        )

    return (
        "[KALO MODE: DIRECT]\n"
        f"Task: {task_text}\n\n"
        "Done means:\n"
        "Complete the task cleanly with minimal changes.\n\n"
        f"{done_line}{risk_line}"
    )


def _internal_error(exc: BaseException) -> str:
    """Never show raw exception text, because it can hold paths, addresses, or keys."""
    return f"Something went wrong inside Kalo ({type(exc).__name__}). Please retry."


def _needs_approval(row: dict[str, Any]) -> bool:
    return bool(row.get("high_risk") or row.get("risk_unknown"))


PROFILE_CONCEPT_SEEDS: dict[str, list[dict[str, Any]]] = {
    "beginner": [
        {
            "concept_id": "caching_ttl",
            "task_title": "Cache product list endpoint",
            "mode": "lead",
            "attempt": 2,
            "accepted": False,
            "attribution": "ai",
            "objective": "Invalidate stale cache entries on write and set a bounded TTL",
            "feedback": "Forgot cache invalidation when product prices update.",
            "age_days": 3,
        },
        {
            "concept_id": "pagination_filtering",
            "task_title": "Paginate orders API",
            "mode": "assist",
            "attempt": 1,
            "accepted": True,
            "attribution": "assisted",
            "objective": "Choose cursor pagination over offset for stable ordering",
            "user_answer": "Use cursor pagination on (created_at, id) to avoid skipped rows.",
            "age_days": 2,
        },
        {
            "concept_id": "unit_mocking",
            "task_title": "Add unit tests for checkout form",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Isolate payment gateway calls using mocks and assert edge cases",
            "user_answer": "Mock the HTTP gateway client and verify empty/declined payload handling.",
            "age_days": 1,
        },
        {
            "concept_id": "unit_mocking",
            "task_title": "Test retry middleware",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Verify deterministic retry counts without real network calls",
            "user_answer": "Inject a stub transport returning 503 then 200 and assert 2 attempts.",
            "age_days": 0.5,
        },
        {
            "concept_id": "feature_preprocessing",
            "task_title": "Fashion-MNIST classifier",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Normalize pixel values to [0, 1] and keep a fixed held-out split",
            "user_answer": "Scale pixels to [0, 1], flatten 28x28 to 784, and use an 80/20 split.",
            "age_days": 1,
        },
        {
            "concept_id": "grpo",
            "task_title": "Align policy model with verifiable rewards",
            "mode": "lead",
            "attempt": 2,
            "accepted": True,
            "attribution": "assisted",
            "objective": "Compare group-relative advantage normalization against PPO critic networks",
            "user_answer": "Normalize rewards within each sampled group so no critic network is needed.",
            "feedback": "Initially confused group baseline with clipped value loss before hint.",
            "age_days": 4,
        },
        {
            "concept_id": "oauth_jwt",
            "task_title": "Verify JWT tokens on API routes",
            "mode": "assist",
            "attempt": 2,
            "accepted": False,
            "attribution": "ai",
            "objective": "Validate signature, exp, aud, and iss claims on every request",
            "feedback": "Missed audience and algorithm allowlist checks.",
            "age_days": 5,
        },
        {
            "concept_id": "rag_hybrid_search",
            "task_title": "Hybrid search for docs Q&A",
            "mode": "assist",
            "attempt": 1,
            "accepted": True,
            "attribution": "assisted",
            "objective": "Combine dense vector similarity with BM25 lexical search and metadata filtering",
            "user_answer": "Fuse vector and BM25 scores with reciprocal rank fusion before reranking.",
            "age_days": 2,
        },
        {
            "concept_id": "mcp_servers_clients",
            "task_title": "Expose internal metrics via MCP",
            "mode": "lead",
            "attempt": 2,
            "accepted": False,
            "attribution": "ai",
            "objective": "Scope read-only MCP tool schemas and explicit approval gates for write tools",
            "feedback": "Left destructive SQL tool unguarded without read-only validation.",
            "age_days": 1,
        },
    ],
    "rusty_expert": [
        {
            "concept_id": "caching_ttl",
            "task_title": "Product list cache layer",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Design cache-aside reads with write-through invalidation and jittered TTL",
            "user_answer": "Cache-aside with versioned keys, jittered TTL, and write invalidation.",
            "age_days": 42,
        },
        {
            "concept_id": "caching_ttl",
            "task_title": "Prevent cache stampede",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Use singleflight request coalescing on hot-key expiry",
            "user_answer": "Coalesce concurrent misses per key with a lock so only one DB query runs.",
            "age_days": 40,
        },
        {
            "concept_id": "joins_aggregations",
            "task_title": "Revenue rollup report",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Write index-friendly grouped joins without duplicate row fan-out",
            "user_answer": "Pre-aggregate line items per order in a CTE before joining accounts.",
            "age_days": 2,
        },
        {
            "concept_id": "query_plans",
            "task_title": "Optimize slow orders lookup",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Inspect EXPLAIN ANALYZE to replace sequential scan with composite index",
            "user_answer": "Add composite index on (tenant_id, created_at DESC) for range scan.",
            "age_days": 3,
        },
        {
            "concept_id": "reentrancy_safety",
            "task_title": "Escrow withdrawal contract",
            "mode": "assist",
            "attempt": 1,
            "accepted": True,
            "attribution": "assisted",
            "objective": "Apply Checks-Effects-Interactions before external ETH transfers",
            "user_answer": "Zero the user's balance state before calling transfer and add nonReentrant.",
            "age_days": 6,
        },
        {
            "concept_id": "regex_tokenization",
            "task_title": "Parse natural-language deadlines",
            "mode": "lead",
            "attempt": 2,
            "accepted": False,
            "attribution": "ai",
            "objective": "Use bounded word-boundary patterns without catastrophic backtracking",
            "feedback": "Used an overly broad greedy pattern that dropped clock phrases.",
            "age_days": 1,
        },
        {
            "concept_id": "kv_cache_management",
            "task_title": "Reduce p99 TTFT on chat serving",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Enable prefix caching and PagedAttention to cut redundant prefill compute",
            "user_answer": "Reuse shared system-prompt KV blocks with prefix caching and cap max concurrent prefill tokens.",
            "age_days": 4,
        },
        {
            "concept_id": "prompt_injection_defense",
            "task_title": "Harden customer-support retrieval agent",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "attribution": "solo",
            "objective": "Isolate untrusted retrieved text from system instructions and restrict tool scopes",
            "user_answer": "Quote retrieved documents as data and enforce allowlisted read-only tools at the backend.",
            "age_days": 2,
        },
        {
            "concept_id": "spec_driven_dev",
            "task_title": "Roll out spec-first coding workflow",
            "mode": "assist",
            "attempt": 1,
            "accepted": True,
            "attribution": "assisted",
            "objective": "Lock acceptance tests and schema contracts before letting coding agents edit",
            "user_answer": "Define Pydantic contracts and edge-case tests first, then run agent implementation against them.",
            "age_days": 3,
        },
    ],
    "reset": [],
}


def _teaching_graph_summary(graph: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for node in graph.get("nodes") or []:
        if node.get("level") == 2 and int(node.get("total_interactions") or 0) > 0:
            out[node["id"]] = {
                "name": node["name"],
                "elo": node["elo"],
                "confidence": node["confidence"],
                "solo": node["solo_count"],
                "assisted": node["assisted_count"],
                "ai": node["ai_count"],
                "knows": node["what_user_knows"],
                "mistakes": node["what_user_mistakes"],
            }
    return out


class FlowService:
    """Orchestrates task lifecycle using pure engine rules, SQLite store, Sarvam helpers, and runners."""

    def __init__(
        self,
        store: Store,
        settings: Settings | None = None,
        *,
        runner: Runner | None = None,
    ) -> None:
        self.store = store
        self.settings = settings or get_settings()
        self._runner = runner
        self.boot_id = uuid.uuid4().hex
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._task_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    async def drain_background(self) -> None:
        """Await any currently running background demo tasks (for tests/shutdown)."""
        while self._bg_tasks:
            pending = list(self._bg_tasks)
            await asyncio.gather(*pending, return_exceptions=True)

    def _usage_hook(self, product: str, model: str, ms: int, ok: bool, detail: str) -> None:
        self.store.log_usage(product, model, ms, ok, detail)

    def _task_lock(self, task_id: str) -> asyncio.Lock:
        """One lock per task, so a double click cannot save the same answer twice."""
        lock = self._task_locks.get(task_id)
        if lock is None:
            lock = asyncio.Lock()
            self._task_locks[task_id] = lock
        return lock

    async def _teaching_generate_json(self, contract: type[Any], instructions: str, data: dict[str, Any]) -> dict[str, Any]:
        return await sarvam_chat.generate_teaching_json(
            contract,
            instructions,
            data,
            settings=self.settings,
            usage_hook=self._usage_hook,
        )

    async def _teaching_assess(self, task_text: str, decision: dict[str, Any], answer: str) -> dict[str, Any]:
        return await sarvam_prism.assess_teaching_response(
            task_text,
            decision,
            answer,
            settings=self.settings,
            usage_hook=self._usage_hook,
        )

    def _teaching_skill_context(self, user_id: str) -> tuple[dict[str, Any], set[str]]:
        profile: dict[str, Any] = {}
        catalogue: list[dict[str, str]] = []
        known: set[str] = set()
        for sid in SKILL_ORDER:
            s_obj = self.get_skill_object(user_id, sid)
            profile[sid] = {
                "score": s_obj["score"],
                "confidence": s_obj["confidence"],
                "times_done": s_obj["times_done"],
                "days_since": s_obj["days_since"],
            }
            catalogue.append({"id": sid, "label": SKILL_LABELS[sid]})
            if s_obj["score"] >= 70 and s_obj["confidence"] >= 0.40:
                known.add(sid)

        graph = self.get_skill_graph(user_id)
        concept_profile = _teaching_graph_summary(graph)
        for node in graph.get("nodes") or []:
            if node.get("level") == 2 and int(node.get("elo") or 1000) >= 1120 and float(node.get("confidence") or 0) >= 0.45:
                known.add(str(node["id"]))

        return {
            "profile": profile,
            "catalogue": catalogue,
            "concept_graph_catalogue": curated_catalogue_for_planner(),
            "concept_profile": concept_profile,
        }, known

    def _get_runner(self) -> Runner:
        if self._runner is not None:
            return self._runner
        return get_runner(self.settings, usage_hook=self._usage_hook)

    # ------------------------------------------------------------------
    # Skill helpers & profiles
    # ------------------------------------------------------------------
    def get_skill_object(self, user_id: str, skill_id: str) -> dict[str, Any]:
        metrics = self.store.assess_skill(user_id, skill_id)
        keep = self.store.get_skill_keep(user_id, skill_id)
        days_since = metrics["days_since"]
        conf = float(metrics["confidence"])
        return {
            "skill": skill_id,
            "label": skill_label(skill_id),
            "score": float(metrics["score"]),
            "confidence": conf,
            "times_done": int(metrics["times_done"]),
            "days_since": days_since,
            "keep": keep,
            "rusty": days_since is not None and days_since > RUSTY_AFTER_DAYS,
            "low_confidence": conf < 0.4,
            "has_evidence": bool(metrics.get("has_evidence", False)),
        }

    def get_user_language(self, user_id: str) -> str:
        from sarvam.translate import SUPPORTED_LANGUAGES

        lang = self.store.get_user_language(user_id)
        return lang if lang in SUPPORTED_LANGUAGES else "en-IN"

    def set_user_language(self, user_id: str, language: str) -> dict[str, Any]:
        from sarvam.translate import SUPPORTED_LANGUAGES

        clean = (language or "").strip()
        if clean not in SUPPORTED_LANGUAGES:
            raise FlowError(
                f"Unsupported language '{clean}'. Choose one of: {', '.join(SUPPORTED_LANGUAGES.keys())}.",
                "bad_request",
                400,
            )
        self.store.set_user_language(user_id, clean)
        return {
            "language": clean,
            "label": SUPPORTED_LANGUAGES[clean],
            "languages": [{"code": k, "label": v} for k, v in SUPPORTED_LANGUAGES.items()],
        }

    async def localize_task(
        self,
        user_id: str,
        task: dict[str, Any],
        *,
        allow_translate: bool | Callable[[], bool] = True,
    ) -> dict[str, Any]:
        lang = self.get_user_language(user_id)
        localized = dict(task)
        localized["language"] = lang
        if lang == "en-IN" or allow_translate is False:
            return localized

        from sarvam.translate import translate_many, translate_text

        allow_call = allow_translate if callable(allow_translate) else None

        reason = localized.get("reason")
        has_reason = isinstance(reason, str) and bool(reason.strip())
        prompt = localized.get("prompt")
        has_prompt_q = isinstance(prompt, dict) and isinstance(prompt.get("question"), str) and bool(prompt["question"].strip())
        raw_options = prompt.get("options") if isinstance(prompt, dict) and isinstance(prompt.get("options"), list) else []
        string_options = [opt for opt in raw_options if isinstance(opt, str)]
        translate_opts = bool(string_options) and isinstance(prompt, dict) and prompt.get("kind") == "assist"

        dialogue = localized.get("dialogue") if isinstance(localized.get("dialogue"), list) else []
        hint_indices = [
            i
            for i, entry in enumerate(dialogue)
            if isinstance(entry, dict) and entry.get("role") == "coach" and isinstance(entry.get("text"), str) and entry["text"].strip()
        ]

        async def _tr_one(text: str):
            return await translate_text(
                text,
                lang,
                settings=self.settings,
                usage_hook=self._usage_hook,
                allow_call=allow_call,
            )

        coros = []
        labels = []
        if has_reason:
            coros.append(_tr_one(reason))
            labels.append("reason")
        if has_prompt_q:
            coros.append(_tr_one(prompt["question"]))
            labels.append("question")
        if translate_opts:
            coros.append(
                translate_many(
                    string_options,
                    lang,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                    allow_call=allow_call,
                )
            )
            labels.append("options")
        if hint_indices:
            coros.append(
                translate_many(
                    [dialogue[i]["text"] for i in hint_indices],
                    lang,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                    allow_call=allow_call,
                )
            )
            labels.append("hints")

        if not coros:
            return localized

        results = await asyncio.gather(*coros, return_exceptions=True)
        by_label = dict(zip(labels, results))

        if "reason" in by_label and not isinstance(by_label["reason"], Exception):
            localized["reason_en"] = reason
            localized["reason"] = by_label["reason"].text

        if isinstance(prompt, dict):
            new_prompt = dict(prompt)
            if "question" in by_label and not isinstance(by_label["question"], Exception):
                new_prompt["question_en"] = prompt["question"]
                new_prompt["question"] = by_label["question"].text
            if "options" in by_label and not isinstance(by_label["options"], Exception):
                tr_opts = by_label["options"]
                option_items = []
                display_options = []
                for idx, eng in enumerate(string_options):
                    tr_label = tr_opts[idx].text if idx < len(tr_opts) else eng
                    option_items.append({"id": f"opt_{idx}", "value": eng, "label": tr_label})
                    display_options.append(tr_label)
                new_prompt["option_items"] = option_items
                new_prompt["display_options"] = display_options
            localized["prompt"] = new_prompt

        if "hints" in by_label and not isinstance(by_label["hints"], Exception):
            tr_hints = by_label["hints"]
            new_dialogue = [dict(e) if isinstance(e, dict) else e for e in dialogue]
            for pos, d_idx in enumerate(hint_indices):
                if pos < len(tr_hints):
                    new_dialogue[d_idx]["text_en"] = new_dialogue[d_idx]["text"]
                    new_dialogue[d_idx]["text"] = tr_hints[pos].text
            localized["dialogue"] = new_dialogue

        return localized

    async def localize_preview(
        self,
        user_id: str,
        preview: dict[str, Any],
        *,
        allow_translate: bool | Callable[[], bool] = True,
    ) -> dict[str, Any]:
        lang = self.get_user_language(user_id)
        out = dict(preview)
        out["language"] = lang
        if lang == "en-IN" or allow_translate is False:
            return out
        reason = out.get("reason")
        if isinstance(reason, str) and reason.strip():
            from sarvam.translate import translate_text

            try:
                tr = await translate_text(
                    reason,
                    lang,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                    allow_call=allow_translate if callable(allow_translate) else None,
                )
                out["reason_en"] = reason
                out["reason"] = tr.text
            except Exception:
                out["reason_en"] = reason
        return out

    def list_skills(self, user_id: str) -> dict[str, Any]:
        skills = [self.get_skill_object(user_id, sid) for sid in SKILL_ORDER]
        return {
            "skills": skills,
            "profile": self.store.get_profile(user_id),
            "mock": self.settings.kalo_mock,
        }

    def get_skill_graph(self, user_id: str) -> dict[str, Any]:
        concept_logs = self.store.get_concept_logs(user_id)
        custom_concepts = self.store.get_custom_concepts(user_id)
        graph = build_knowledge_graph_payload(concept_logs, custom_concepts)
        graph["profile"] = self.store.get_profile(user_id)
        graph["mock"] = self.settings.kalo_mock
        return graph

    def get_concept_detail(self, user_id: str, concept_id: str) -> dict[str, Any]:
        resolved_id = resolve_concept_id(concept_id)
        graph = self.get_skill_graph(user_id)
        node = next((n for n in graph["nodes"] if n["id"] == resolved_id), None)
        if node is None:
            raise FlowError(f"Unknown concept: {concept_id}", "not_found", 404)
        all_logs = self.store.get_concept_logs(user_id, resolved_id).get(resolved_id, [])
        return {
            "concept": node,
            "logs": all_logs[::-1],
            "mock": self.settings.kalo_mock,
        }

    def set_skill_keep(self, user_id: str, skill_id: str, keep: bool) -> dict[str, Any]:
        if skill_id not in SKILL_LABELS or skill_id == "other":
            raise FlowError(f"Unknown skill: {skill_id}", "not_found", 404)
        self.store.set_skill_keep(user_id, skill_id, keep)
        return self.get_skill_object(user_id, skill_id)

    async def estimate_past_work(self, user_id: str, summary: str) -> dict[str, Any]:
        from sarvam import past_work as sarvam_past_work

        res = await sarvam_past_work.estimate_past_work(
            summary,
            settings=self.settings,
            usage_hook=self._usage_hook,
        )
        if not res.ok:
            status = 400 if "empty" in (res.error or "").lower() or "characters" in (res.error or "").lower() else 503
            raise FlowError(res.error or "Prism is unavailable. Nothing was saved.", "past_work_failed", status)
        return {
            "ok": True,
            "estimates": [
                {
                    "skill": e.skill,
                    "label": skill_label(e.skill),
                    "level": e.level,
                    "confidence_prob": e.confidence_prob,
                }
                for e in res.estimates
            ],
            "mock": bool(res.mock),
        }

    def save_past_work(self, user_id: str, estimates: list[dict[str, Any]]) -> dict[str, Any]:
        from sarvam.past_work import PAST_WORK_LEVEL_SCORES, PAST_WORK_SKILLS

        validated: list[tuple[str, str]] = []
        for item in estimates:
            skill_id = str(item.get("skill") or "").strip()
            level = str(item.get("level") or "").strip().lower()
            if skill_id not in PAST_WORK_SKILLS:
                raise FlowError(f"Unknown skill '{skill_id}'.", "bad_request", 400)
            if level not in PAST_WORK_LEVEL_SCORES:
                raise FlowError(
                    f"Level for '{skill_id}' must be one of: {', '.join(PAST_WORK_LEVEL_SCORES.keys())}.",
                    "bad_request",
                    400,
                )
            validated.append((skill_id, level))
        saved: list[str] = []
        for skill_id, level in validated:
            self.store.replace_past_work_evidence(
                user_id,
                skill_id,
                PAST_WORK_LEVEL_SCORES[level],
                note=f"past_work_{level}",
            )
            saved.append(skill_id)
        return {
            "ok": True,
            "saved": saved,
            "skills": [self.get_skill_object(user_id, sid) for sid in SKILL_ORDER],
        }

    def load_profile(self, user_id: str, profile_id: str, *, confirm: bool = False) -> dict[str, Any]:
        if profile_id not in PROFILE_SEEDS:
            raise FlowError(
                "Profile must be 'beginner', 'rusty_expert', or 'reset'.",
                "bad_request",
                400,
            )
        if not confirm and self.store.has_real_evidence(user_id):
            raise FlowError(
                "This replaces your own skill history, and it cannot be undone.",
                "confirmation_required",
                409,
            )
        profile_name = "default" if profile_id == "reset" else profile_id
        self.store.replace_user_profile_data(user_id, profile_name, PROFILE_SEEDS[profile_id])
        self.store.replace_concept_profile_seeds(user_id, PROFILE_CONCEPT_SEEDS.get(profile_id, []))
        skills = [self.get_skill_object(user_id, sid) for sid in SKILL_ORDER]
        return {
            "profile": profile_name,
            "label": PROFILE_LABELS[profile_id],
            "sample": profile_id != "reset",
            "skills": skills,
            "mock": self.settings.kalo_mock,
        }

    # ------------------------------------------------------------------
    # Response shaping
    # ------------------------------------------------------------------
    def _build_inputs(self, user_id: str, row: dict[str, Any]) -> dict[str, Any]:
        sid = row.get("skill") or "other"
        if sid in SKILL_LABELS and sid != "other":
            s_obj = self.get_skill_object(user_id, sid)
            score = s_obj["score"]
            confidence = s_obj["confidence"]
            days_since = s_obj["days_since"]
            times_done = s_obj["times_done"]
            keep = s_obj["keep"]
        else:
            score = 0.0
            confidence = 0.0
            days_since = None
            times_done = 0
            keep = True
        return {
            "skill": sid,
            "skill_label": skill_label(sid),
            "score": score,
            "confidence": confidence,
            "days_since": days_since,
            "times_done": times_done,
            "high_risk": bool(row.get("high_risk")),
            "risk_unknown": bool(row.get("risk_unknown")),
            "hours_left": row.get("hours_left"),
            "keep": keep,
        }

    def format_task(self, user_id: str, row: dict[str, Any]) -> dict[str, Any]:
        sid = row.get("skill") or "other"
        raw_prompt = row.get("prompt")
        public_prompt = (
            {k: v for k, v in raw_prompt.items() if k != "expected_key_point"}
            if isinstance(raw_prompt, dict)
            else raw_prompt
        )
        raw_lesson = row.get("lesson")
        sanitized_lesson = teaching_engine.public_lesson(raw_lesson) if isinstance(raw_lesson, dict) else None
        return {
            "id": row["id"],
            "text": row["text"],
            "state": row["state"],
            "skill": sid,
            "skill_label": skill_label(sid),
            "tag_probability": float(row.get("tag_probability") or 0.0),
            "top_skills": row.get("top_skills") or [],
            "needs_self_rating": bool(row.get("needs_self_rating")),
            "hours_left": row.get("hours_left"),
            "high_risk": bool(row.get("high_risk")),
            "risk_reason": row.get("risk_reason"),
            "user_lowered_risk": bool(row.get("user_lowered_risk")),
            "risk_unknown": bool(row.get("risk_unknown")),
            "mode": row.get("mode"),
            "rule": row.get("rule"),
            "reason": row.get("reason"),
            "suggested_mode": row.get("suggested_mode"),
            "inputs": self._build_inputs(user_id, row),
            "prompt": public_prompt,
            "lesson": sanitized_lesson,
            "hints_used": int(row.get("hints_used") or 0),
            "dialogue": row.get("dialogue") or [],
            "brief": row.get("brief"),
            "runner": row.get("runner") or self.settings.runner,
            "runner_ref": row.get("runner_ref"),
            "runner_status": row.get("runner_status"),
            "runner_url": row.get("runner_url"),
            "result": row.get("result"),
            "approval_status": row.get("approval_status"),
            "skill_before": row.get("skill_before"),
            "skill_after": row.get("skill_after"),
            "notice": row.get("notice"),
            "error": row.get("error"),
            "mock": self.settings.kalo_mock,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_tasks(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """Most recent tasks first, with just enough to show a list."""
        return [
            {
                "id": row["id"],
                "text": row["text"],
                "state": row["state"],
                "mode": row.get("mode"),
                "skill": row.get("skill") or "other",
                "skill_label": skill_label(row.get("skill")),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in self.store.list_tasks(user_id, limit)
        ]

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        row = self.store.fail_task_if_stale_running(user_id, task_id, current_boot_id=self.boot_id)
        if row is None:
            raise FlowError("Task not found.", "not_found", 404)
        return self.format_task(user_id, row)

    async def poll_task(self, user_id: str, task_id: str) -> dict[str, Any]:
        self.store.fail_unconfirmed_mcp_tasks(task_id=task_id)
        row = self.store.fail_task_if_stale_running(user_id, task_id, current_boot_id=self.boot_id)
        if row is None:
            raise FlowError("Task not found.", "not_found", 404)

        if row["state"] == "running" and row.get("runner") == "mcp" and row.get("runner_ref"):
            res = await self._get_runner().status(str(row["runner_ref"]))
            sid = row.get("skill") or "other"
            if res.runner_status == "working":
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "running",
                        "runner_status": "working",
                        "runner_url": res.runner_url or row.get("runner_url"),
                        "notice": None,
                        "error": None,
                    },
                    expected_state="running",
                )
                row = updated or self._require_task(user_id, task_id)
            elif res.runner_status == "plan_review":
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "running",
                        "runner_status": "plan_review",
                        "runner_url": res.runner_url or row.get("runner_url"),
                        "notice": "Needs your review. Open the link to review the plan.",
                        "error": None,
                    },
                    expected_state="running",
                )
                row = updated or self._require_task(user_id, task_id)
            elif res.runner_status == "review" or (res.runner_status == "done" and _needs_approval(row)):
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "awaiting_approval",
                        "approval_status": "pending",
                        "result": res.result,
                        "runner_status": res.runner_status,
                        "runner_url": res.runner_url or row.get("runner_url"),
                        "notice": "Built, waiting for your approval.",
                        "error": None,
                        "prompt": None,
                    },
                    expected_state="running",
                )
                row = updated or self._require_task(user_id, task_id)
            elif res.runner_status == "done":
                result_summary = ""
                if isinstance(res.result, dict):
                    result_summary = str(res.result.get("explanation") or res.result.get("filename") or "")
                explain_prompt = await self._explain_prompt(sid, row["text"], result_summary)
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "explain",
                        "result": res.result,
                        "runner_status": "done",
                        "runner_url": res.runner_url or row.get("runner_url"),
                        "notice": None,
                        "error": None,
                        "prompt": explain_prompt,
                    },
                    expected_state="running",
                )
                row = updated or self._require_task(user_id, task_id)
            elif res.runner_status in {"failed", "cancelled"}:
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "failed",
                        "runner_status": res.runner_status,
                        "runner_url": res.runner_url or row.get("runner_url"),
                        "error": res.error or "Task failed in MCP runner.",
                        "notice": None,
                        "prompt": None,
                    },
                    expected_state="running",
                )
                row = updated or self._require_task(user_id, task_id)
            elif res.runner_status == "not_connected":
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "running",
                        "runner_url": res.runner_url or row.get("runner_url"),
                        "notice": "MCP runner temporarily unreachable; will keep checking.",
                    },
                    expected_state="running",
                )
                row = updated or self._require_task(user_id, task_id)

        return self.format_task(user_id, row)

    def _require_task(self, user_id: str, task_id: str) -> dict[str, Any]:
        row = self.store.get_task(user_id, task_id)
        if row is None:
            raise FlowError("Task not found.", "not_found", 404)
        return row

    # ------------------------------------------------------------------
    # Coach question helpers (fail-soft with templates)
    # ------------------------------------------------------------------
    async def _level_prompt(self, skill_id: str, task_text: str) -> dict[str, Any]:
        label = skill_label(skill_id)
        default_q, default_key = LEVEL_FALLBACKS.get(
            skill_id,
            (
                f"In one sentence, what is the main thing to get right with {label} here?",
                f"Clear, accurate core concept for {label}.",
            ),
        )
        question, key_point, is_mock = default_q, default_key, self.settings.kalo_mock
        try:
            from sarvam import chat as sarvam_chat

            cq = await sarvam_chat.generate_level_question(
                skill_id,
                task_text,
                settings=self.settings,
                usage_hook=self._usage_hook,
            )
            if cq and cq.question:
                question = cq.question
                key_point = cq.expected_key_point or default_key
                is_mock = bool(cq.mock)
        except Exception:
            pass
        return {
            "kind": "level",
            "question": question,
            "options": [],
            "expected_key_point": key_point,
            "missing_items": [],
            "checklist": None,
            "can_fill_gaps": False,
            "can_skip": True,
            "mock": is_mock,
        }

    async def _assist_prompt(self, skill_id: str, task_text: str) -> dict[str, Any]:
        label = skill_label(skill_id)
        question = f"Which {label} approach fits this task best?"
        options = [
            "Simplest clear approach first",
            "Extra safety checks and validation",
            "Let me describe my own choice",
        ]
        key_point = "Trade-off between simplicity and safety."
        is_mock = self.settings.kalo_mock
        try:
            from sarvam import chat as sarvam_chat

            cq = await sarvam_chat.generate_assist_question(
                skill_id,
                task_text,
                settings=self.settings,
                usage_hook=self._usage_hook,
            )
            if cq and cq.question:
                question = cq.question
                options = list(cq.options) if cq.options else options
                key_point = cq.expected_key_point or key_point
                is_mock = bool(cq.mock)
        except Exception:
            pass
        return {
            "kind": "assist",
            "question": question,
            "options": options,
            "expected_key_point": key_point,
            "missing_items": [],
            "checklist": None,
            "can_fill_gaps": False,
            "can_skip": True,
            "mock": is_mock,
        }

    def _lead_prompt(
        self,
        *,
        question: str | None = None,
        checklist: dict[str, bool] | None = None,
        missing_items: list[str] | None = None,
        hints_used: int = 0,
        is_mock: bool | None = None,
    ) -> dict[str, Any]:
        missing = list(missing_items) if missing_items is not None else list(DESIGN_KEYS)
        return {
            "kind": "lead",
            "question": question
            or "Describe your design: main parts, data flow, one edge case, and how you will know it is done.",
            "options": [],
            "expected_key_point": "main_parts, data_flow, edge_case, done_criteria",
            "missing_items": missing,
            "checklist": checklist,
            "can_fill_gaps": hints_used >= 2 and bool(missing),
            "can_skip": False,
            "mock": self.settings.kalo_mock if is_mock is None else bool(is_mock),
        }

    async def _lead_hint(
        self,
        skill_id: str,
        task_text: str,
        design_text: str,
        missing_items: list[str],
    ) -> tuple[str, bool]:
        pretty_missing = ", ".join(item.replace("_", " ") for item in missing_items)
        fallback = f"Your design is missing: {pretty_missing}. What would you add for that?"
        try:
            from sarvam import chat as sarvam_chat

            ch = await sarvam_chat.generate_lead_hint(
                skill_id,
                task_text,
                design_text,
                missing_items,
                settings=self.settings,
                usage_hook=self._usage_hook,
            )
            if ch and ch.hint:
                return ch.hint, bool(ch.mock)
        except Exception:
            pass
        return fallback, self.settings.kalo_mock

    async def _explain_prompt(self, skill_id: str, task_text: str, result_summary: str) -> dict[str, Any]:
        label = skill_label(skill_id)
        question = f"In your own words, why does this {label} solution work for the task?"
        key_point = "Clear causal explanation of the approach and trade-off."
        is_mock = self.settings.kalo_mock
        try:
            from sarvam import chat as sarvam_chat

            cq = await sarvam_chat.generate_explain_question(
                skill_id,
                task_text,
                result_summary,
                settings=self.settings,
                usage_hook=self._usage_hook,
            )
            if cq and cq.question:
                question = cq.question
                key_point = cq.expected_key_point or key_point
                is_mock = bool(cq.mock)
        except Exception:
            pass
        return {
            "kind": "explain",
            "question": question,
            "options": [],
            "expected_key_point": key_point,
            "missing_items": [],
            "checklist": None,
            "can_fill_gaps": False,
            "can_skip": True,
            "mock": is_mock,
        }

    # ------------------------------------------------------------------
    # Decision evaluation helper
    # ------------------------------------------------------------------
    def _evaluate_rule(self, user_id: str, row: dict[str, Any], *, hours_left_override: Any = "__unset__") -> tuple[str, str, str, dict[str, Any]]:
        sid = row.get("skill") or "other"
        hours_left = row.get("hours_left") if hours_left_override == "__unset__" else hours_left_override
        if sid in SKILL_LABELS and sid != "other":
            s_obj = self.get_skill_object(user_id, sid)
            score = s_obj["score"]
            confidence = s_obj["confidence"]
            days_since = s_obj["days_since"]
            keep = s_obj["keep"]
        else:
            score = 0.0
            confidence = 0.0
            days_since = None
            keep = True

        rule_input = RuleTask(
            just_do_it=bool(row.get("just_do_it")),
            high_risk=bool(row.get("high_risk")),
            hours_left=hours_left,
            tag_probability=float(row.get("tag_probability") or 0.0),
            keep=keep,
            score=score,
            confidence=confidence,
            days_since=days_since,
            skipped_question=bool(row.get("skipped_question")),
            answered_question=bool(row.get("answered_question")),
            risk_unknown=bool(row.get("risk_unknown")),
        )
        outcome, rule = decide(rule_input)
        reason = format_reason(
            rule,
            skill=sid,
            hours_left=hours_left,
            risk_reason=row.get("risk_reason"),
            days_since=days_since,
            score=score,
        )
        inputs = {
            "skill": sid,
            "skill_label": skill_label(sid),
            "tag_probability": float(row.get("tag_probability") or 0.0),
            "score": score,
            "confidence": confidence,
            "days_since": days_since,
            "keep": keep,
            "high_risk": bool(row.get("high_risk")),
            "hours_left": hours_left,
            "just_do_it": bool(row.get("just_do_it")),
            "skipped_question": bool(row.get("skipped_question")),
            "answered_question": bool(row.get("answered_question")),
        }
        return outcome, rule, reason, inputs

    async def _apply_decision(
        self,
        user_id: str,
        row: dict[str, Any],
        *,
        extra_updates: dict[str, Any] | None = None,
        overridden_to: str | None = None,
    ) -> dict[str, Any]:
        outcome, rule, reason, inputs = self._evaluate_rule(user_id, row)
        sid = row.get("skill") or "other"
        updates: dict[str, Any] = dict(extra_updates or {})
        updates.update({"rule": rule, "reason": reason, "brief": None})

        if outcome == "ask_skill":
            top_options = row.get("top_skills") or []
            if not top_options:
                top_options = [
                    {"skill": s, "label": skill_label(s), "probability": 0.0}
                    for s in ("caching", "rest_api", "sql")
                ]
            updates.update(
                {
                    "state": "needs_skill",
                    "mode": None,
                    "suggested_mode": None,
                    "needs_self_rating": False,
                    "prompt": {
                        "kind": "skill",
                        "question": "Which skill matters most for this task?",
                        "options": top_options,
                        "expected_key_point": None,
                        "missing_items": [],
                        "checklist": None,
                        "can_fill_gaps": False,
                        "can_skip": False,
                        "mock": self.settings.kalo_mock,
                    },
                }
            )
        elif outcome == "ask_level":
            has_rating = self.store.has_self_rating(user_id, sid)
            times_done = int(self.store.assess_skill(user_id, sid)["times_done"])
            if not has_rating and times_done == 0:
                updates.update(
                    {
                        "state": "needs_level",
                        "mode": None,
                        "suggested_mode": None,
                        "needs_self_rating": True,
                        "prompt": {
                            "kind": "self_rating",
                            "question": f"How familiar are you with {skill_label(sid)} right now?",
                            "options": ["New", "Some", "Confident"],
                            "expected_key_point": None,
                            "missing_items": [],
                            "checklist": None,
                            "can_fill_gaps": False,
                            "can_skip": True,
                            "mock": False,
                        },
                    }
                )
            else:
                level_prompt = await self._level_prompt(sid, row["text"])
                updates.update(
                    {
                        "state": "needs_level",
                        "mode": None,
                        "suggested_mode": None,
                        "needs_self_rating": False,
                        "prompt": level_prompt,
                    }
                )
        else:
            updates.update(
                {
                    "state": "decided",
                    "mode": outcome,
                    "suggested_mode": outcome,
                    "needs_self_rating": False,
                    "prompt": None,
                }
            )
            if sid in SKILL_LABELS and sid != "other" and row.get("skill_before") is None:
                updates["skill_before"] = self.get_skill_object(user_id, sid)

        updated = self.store.update_task(user_id, row["id"], updates)
        self.store.log_decision(row["id"], inputs, outcome, rule, overridden_to=overridden_to)
        return self.format_task(user_id, updated)

    # ------------------------------------------------------------------
    # Public task operations
    # ------------------------------------------------------------------
    async def create_task(
        self,
        user_id: str,
        text: str,
        hours_left: float | None = None,
        high_risk: bool = False,
        client_ip: str | None = None,
    ) -> dict[str, Any]:
        clean_text = (text or "").strip()
        if not clean_text:
            raise FlowError("Task text cannot be empty.", "bad_request", 400)

        if self.settings.kalo_public:
            if len(clean_text) > MAX_PUBLIC_TEXT_CHARS:
                raise FlowError(
                    f"Task text must be {MAX_PUBLIC_TEXT_CHARS} characters or fewer in public demo mode.",
                    "bad_request",
                    400,
                )

        if hours_left is not None and (not math.isfinite(hours_left) or hours_left < 0):
            raise FlowError("Deadline hours_left must be a non-negative finite number.", "bad_request", 400)

        if self.settings.kalo_public:
            limits = [(user_id, MAX_PUBLIC_TASKS_PER_USER)]
            if client_ip:
                limits.append((client_ip, MAX_PUBLIC_TASKS_PER_IP))
            blocked = self.store.reserve_rate_limit("tasks", limits, MAX_PUBLIC_TASKS_TOTAL)
            if blocked == user_id:
                raise FlowError(
                    "Daily limit reached for your browser session (20 tasks per UTC day).",
                    "rate_limited",
                    429,
                )
            if blocked:
                raise FlowError("Public demo daily limit reached. Please try again tomorrow.", "rate_limited", 429)

        task_id = f"tsk_{uuid.uuid4().hex[:12]}"
        notice: str | None = None
        prism_high_risk = False
        risk_checked = False
        skill = "other"
        tag_probability = 0.0
        top_skills: list[dict[str, Any]] = []

        try:
            tag = await sarvam_prism.tag_and_risk(
                clean_text,
                settings=self.settings,
                usage_hook=self._usage_hook,
            )
            if not tag.ok:
                notice = PRISM_UNAVAILABLE_NOTICE
            else:
                risk_checked = True
                skill = tag.skill if tag.skill in SKILL_LABELS else "other"
                tag_probability = float(tag.tag_probability or 0.0)
                top_skills = _format_top_skills(tag.top_skills)
                prism_high_risk = bool(tag.prism_high_risk)
        except Exception:
            notice = PRISM_UNAVAILABLE_NOTICE

        final_high_risk, risk_reason = combine_risk(
            user_risk=bool(high_risk),
            text=clean_text,
            prism_high_risk=prism_high_risk,
            user_lowered=False,
        )

        skill_before = self.get_skill_object(user_id, skill) if skill != "other" else None

        row = self.store.create_task(
            {
                "id": task_id,
                "user_id": user_id,
                "text": clean_text,
                "state": "new",
                "skill": skill,
                "tag_probability": tag_probability,
                "top_skills": top_skills,
                "hours_left": hours_left,
                "high_risk": final_high_risk,
                "risk_reason": risk_reason,
                "user_lowered_risk": False,
                "risk_unknown": not risk_checked and not final_high_risk,
                "runner": self.settings.runner,
                "notice": notice,
                "skill_before": skill_before,
                "dialogue": [],
            }
        )
        return await self._apply_decision(user_id, row)

    async def select_skill(self, user_id: str, task_id: str, skill: str) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        if row["state"] not in PRE_RUN_STATES:
            raise FlowError("Cannot change the skill after the task has started.", "invalid_transition", 400)
        if skill not in SKILL_LABELS or skill == "other":
            raise FlowError(f"Please choose a specific valid skill (got '{skill}').", "bad_request", 400)

        row["skill"] = skill
        row["tag_probability"] = 1.0
        row["skill_before"] = self.get_skill_object(user_id, skill)
        if row.get("notice") == PRISM_UNAVAILABLE_NOTICE:
            row["notice"] = None

        return await self._apply_decision(
            user_id,
            row,
            extra_updates={
                "skill": skill,
                "tag_probability": 1.0,
                "skill_before": row["skill_before"],
                "notice": row.get("notice"),
            },
        )

    async def set_self_rating(self, user_id: str, task_id: str, level: int) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        if row["state"] not in PRE_RUN_STATES:
            raise FlowError("Cannot set a self-rating after the task has started.", "invalid_transition", 400)
        if row["state"] != "needs_level" or not row.get("needs_self_rating"):
            raise FlowError("This task is not asking for a self-rating.", "invalid_transition", 400)
        if level not in SELF_RATING:
            raise FlowError("Self-rating level must be 1, 2, or 3.", "bad_request", 400)
        sid = row.get("skill") or "other"
        if sid == "other":
            raise FlowError("Pick a skill before setting a self-rating.", "invalid_transition", 400)

        if not self.store.has_self_rating(user_id, sid):
            self.store.add_evidence(
                user_id,
                sid,
                "self_rating",
                SELF_RATING[level],
                hints=0,
                task_id=task_id,
                note=f"level_{level}",
            )

        row["needs_self_rating"] = False
        row["skill_before"] = self.get_skill_object(user_id, sid)
        return await self._apply_decision(
            user_id,
            row,
            extra_updates={
                "needs_self_rating": False,
                "skill_before": row["skill_before"],
            },
        )

    async def start_task(self, user_id: str, task_id: str) -> dict[str, Any]:
        async with self._task_lock(task_id):
            return await self._start_task(user_id, task_id)

    async def _start_task(self, user_id: str, task_id: str) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        state = row["state"]

        # Idempotent guard: never double-run when already running, awaiting approval, explain, or done.
        if state in {"running", "awaiting_approval", "explain", "done"}:
            return self.format_task(user_id, row)

        if state == "collecting":
            return self.format_task(user_id, row)

        if state not in {"decided", "ready", "failed"}:
            raise FlowError(f"Task cannot start from state '{state}'.", "invalid_transition", 400)

        mode = row.get("mode") or "direct"
        sid = row.get("skill") or "other"

        if state == "decided" and mode in {"assist", "lead"} and row.get("rule") != "override":
            outcome, rule, _reason, _inputs = self._evaluate_rule(user_id, row)
            if outcome == "direct" and rule == "urgent":
                return await self._apply_decision(
                    user_id,
                    row,
                    extra_updates={"notice": "The deadline is close now, so I switched this to Direct."},
                )

        if state == "decided" and mode in {"assist", "lead"}:
            skill_before = row.get("skill_before")
            if skill_before is None and sid != "other":
                skill_before = self.get_skill_object(user_id, sid)
            skills_context, known_skill_ids = self._teaching_skill_context(user_id)
            lesson = await teaching_engine.initialize_lesson(
                task_text=row["text"],
                mode=mode,
                skills_context=skills_context,
                known_skill_ids=known_skill_ids,
                generate_json=self._teaching_generate_json,
            )
            dec = teaching_engine.current_decision(lesson)
            if dec is not None:
                prompt = {
                    "kind": mode,
                    "question": dec.question,
                    "options": [o.text for o in dec.options] if mode == "assist" else [],
                    "expected_key_point": "; ".join(dec.rubric) if dec.rubric else dec.objective,
                    "missing_items": list(DESIGN_KEYS) if mode == "lead" else [],
                    "checklist": None,
                    "can_fill_gaps": False,
                    "can_skip": mode == "assist",
                    "lesson_title": (lesson.get("plan") or {}).get("title") if isinstance(lesson.get("plan"), dict) else None,
                    "mock": self.settings.kalo_mock,
                }
            elif mode == "assist":
                prompt = await self._assist_prompt(sid, row["text"])
            else:
                prompt = self._lead_prompt()
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "collecting",
                    "prompt": prompt,
                    "lesson": lesson,
                    "skill_before": skill_before,
                    "error": None,
                },
                expected_state="decided",
            )
            return self.format_task(user_id, updated or self._require_task(user_id, task_id))

        lesson_section = teaching_engine.lesson_brief_section(row.get("lesson"))
        brief = row.get("brief") or build_brief(
            mode,
            row["text"],
            design_text=row.get("design_text") or "",
            lesson_section=lesson_section,
            high_risk=_needs_approval(row),
        )
        return await self._execute_runner(user_id, row, brief)

    async def _execute_runner(
        self,
        user_id: str,
        row: dict[str, Any],
        brief: str,
        *,
        extra_updates: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task_id = row["id"]
        sid = row.get("skill") or "other"

        if extra_updates:
            self.store.update_task(user_id, task_id, extra_updates)

        claimed = self.store.claim_task_for_run(
            user_id,
            task_id,
            allowed_states=("decided", "collecting", "ready", "failed"),
        )
        if not claimed:
            current = self._require_task(user_id, task_id)
            return self.format_task(user_id, current)

        current = self._require_task(user_id, task_id)
        skill_before = current.get("skill_before")
        if skill_before is None and sid != "other":
            skill_before = self.get_skill_object(user_id, sid)

        self.store.update_task(
            user_id,
            task_id,
            {"brief": brief, "skill_before": skill_before},
        )

        runner = self._get_runner()
        if getattr(runner, "name", "") == "demo":
            run_ref = f"demo_{uuid.uuid4().hex[:12]}"
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "brief": brief,
                    "skill_before": skill_before,
                    "runner": "demo",
                    "runner_ref": run_ref,
                    "runner_status": "working",
                    "boot_id": self.boot_id,
                    "error": None,
                    "prompt": None,
                },
            )
            bg = asyncio.create_task(
                self._run_demo_background(user_id, task_id, run_ref, current, brief, runner)
            )
            self._bg_tasks.add(bg)
            bg.add_done_callback(self._bg_tasks.discard)
            return self.format_task(user_id, updated)

        run_res = await runner.start(current, brief)

        if not run_res.ok:
            if run_res.runner_status == "not_connected":
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "ready",
                        "runner": run_res.runner,
                        "runner_ref": run_res.runner_ref,
                        "runner_status": run_res.runner_status,
                        "runner_url": run_res.runner_url,
                        "error": run_res.error or "MCP runner isn't running.",
                        "notice": "MCP runner isn't running. Retry when connected.",
                        "prompt": None,
                    },
                )
                return self.format_task(user_id, updated)
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "failed",
                    "runner": run_res.runner,
                    "runner_ref": run_res.runner_ref,
                    "runner_status": run_res.runner_status,
                    "runner_url": run_res.runner_url,
                    "error": run_res.error or "Runner failed.",
                    "prompt": None,
                },
            )
            return self.format_task(user_id, updated)

        if run_res.runner == "mcp" and run_res.result is None:
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "running",
                    "runner": "mcp",
                    "runner_ref": run_res.runner_ref,
                    "runner_status": run_res.runner_status or "todo",
                    "runner_url": run_res.runner_url,
                    "error": None,
                    "notice": "Task started in MCP runner. Polling status...",
                    "prompt": None,
                },
            )
            return self.format_task(user_id, updated)

        if _needs_approval(current):
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "awaiting_approval",
                    "approval_status": "pending",
                    "runner": run_res.runner,
                    "runner_ref": run_res.runner_ref,
                    "runner_status": run_res.runner_status,
                    "runner_url": run_res.runner_url,
                    "result": run_res.result,
                    "error": None,
                    "notice": "Waiting for your approval before finishing.",
                    "prompt": None,
                },
            )
            return self.format_task(user_id, updated)

        result_summary = ""
        if isinstance(run_res.result, dict):
            result_summary = str(run_res.result.get("explanation") or run_res.result.get("filename") or "")

        explain_prompt = await self._explain_prompt(sid, current["text"], result_summary)
        updated = self.store.update_task(
            user_id,
            task_id,
            {
                "state": "explain",
                "runner": run_res.runner,
                "runner_ref": run_res.runner_ref,
                "runner_status": run_res.runner_status,
                "runner_url": run_res.runner_url,
                "result": run_res.result,
                "error": None,
                "prompt": explain_prompt,
            },
        )
        return self.format_task(user_id, updated)

    async def _run_demo_background(
        self,
        user_id: str,
        task_id: str,
        run_ref: str,
        current: dict[str, Any],
        brief: str,
        runner: Runner,
    ) -> None:
        sid = current.get("skill") or "other"
        needs_approval = _needs_approval(current)

        async def _safe_start() -> Any:
            try:
                return await runner.start(current, brief)
            except Exception as exc:
                return exc

        try:
            run_res = await _safe_start()

            if isinstance(run_res, Exception):
                self.store.complete_demo_run(
                    user_id,
                    task_id,
                    run_ref,
                    {
                        "state": "failed",
                        "runner": "demo",
                        "runner_status": "failed",
                        "error": _internal_error(run_res),
                        "prompt": None,
                        "boot_id": None,
                    },
                )
                return

            if not run_res.ok:
                self.store.complete_demo_run(
                    user_id,
                    task_id,
                    run_ref,
                    {
                        "state": "failed",
                        "runner": run_res.runner,
                        "runner_status": run_res.runner_status or "failed",
                        "runner_url": run_res.runner_url,
                        "error": run_res.error or "Runner failed.",
                        "prompt": None,
                        "boot_id": None,
                    },
                )
                return

            if needs_approval:
                self.store.complete_demo_run(
                    user_id,
                    task_id,
                    run_ref,
                    {
                        "state": "awaiting_approval",
                        "approval_status": "pending",
                        "runner": run_res.runner,
                        "runner_status": run_res.runner_status,
                        "runner_url": run_res.runner_url,
                        "result": run_res.result,
                        "error": None,
                        "notice": "Waiting for your approval before finishing.",
                        "prompt": None,
                        "boot_id": None,
                    },
                )
                return

            result = run_res.result if isinstance(run_res.result, dict) else {}
            summary = str(result.get("explanation") or result.get("filename") or "")
            explain_prompt = await self._explain_prompt(sid, current["text"], summary)
            self.store.complete_demo_run(
                user_id,
                task_id,
                run_ref,
                {
                    "state": "explain",
                    "runner": run_res.runner,
                    "runner_status": run_res.runner_status,
                    "runner_url": run_res.runner_url,
                    "result": run_res.result,
                    "error": None,
                    "prompt": explain_prompt,
                    "boot_id": None,
                },
            )
        except Exception as exc:
            self.store.complete_demo_run(
                user_id,
                task_id,
                run_ref,
                {
                    "state": "failed",
                    "runner": "demo",
                    "runner_status": "failed",
                    "error": _internal_error(exc),
                    "prompt": None,
                    "boot_id": None,
                },
            )

    async def approve_task(self, user_id: str, task_id: str, approved: bool) -> dict[str, Any]:
        async with self._task_lock(task_id):
            return await self._approve_task(user_id, task_id, approved)

    async def _approve_task(self, user_id: str, task_id: str, approved: bool) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        if row["state"] != "awaiting_approval":
            raise FlowError(
                f"Task is not awaiting approval (state: '{row['state']}').",
                "invalid_transition",
                400,
            )
        sid = row.get("skill") or "other"
        dialogue = list(row.get("dialogue") or [])
        agent_waiting = row.get("runner") == "mcp" and row.get("runner_status") == "review"
        agent_note = f" {AGENT_APPROVAL_NOTICE}" if agent_waiting else ""
        if not approved:
            dialogue = _append_dialogue(dialogue, "system", "note", "Result rejected by you.")
            skill_after = self.get_skill_object(user_id, sid) if sid != "other" else None
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "done",
                    "approval_status": "rejected",
                    "dialogue": dialogue,
                    "prompt": None,
                    "notice": f"Result rejected. Kept for reference.{agent_note}",
                    "skill_after": skill_after,
                },
            )
            return self.format_task(user_id, updated)

        dialogue = _append_dialogue(dialogue, "system", "note", "Result approved by you.")
        mode = row.get("mode") or "direct"
        if mode in {"assist", "lead"}:
            result_summary = ""
            if isinstance(row.get("result"), dict):
                result_summary = str(row["result"].get("explanation") or row["result"].get("filename") or "")
            explain_prompt = await self._explain_prompt(sid, row["text"], result_summary)
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "explain",
                    "approval_status": "approved",
                    "dialogue": dialogue,
                    "prompt": explain_prompt,
                    "notice": f"Result approved.{agent_note}",
                },
            )
            return self.format_task(user_id, updated)

        skill_after = self.get_skill_object(user_id, sid) if sid != "other" else None
        updated = self.store.update_task(
            user_id,
            task_id,
            {
                "state": "done",
                "approval_status": "approved",
                "dialogue": dialogue,
                "prompt": None,
                "notice": f"Result approved.{agent_note}",
                "skill_after": skill_after,
            },
        )
        return self.format_task(user_id, updated)

    def _moved_on(self, user_id: str, row: dict[str, Any]) -> dict[str, Any] | None:
        """The task as it is now, if another action (such as Just do it) changed it while we waited."""
        current = self._require_task(user_id, row["id"])
        same = (current["state"], current["mode"], current.get("prompt")) == (
            row["state"],
            row["mode"],
            row.get("prompt"),
        )
        return None if same else self.format_task(user_id, current)

    async def submit_answer(
        self,
        user_id: str,
        task_id: str,
        text: str = "",
        *,
        skip: bool = False,
        fill_gaps: bool = False,
        selected_option: str | None = None,
        option_id: str | None = None,
        reason: str | None = None,
        action: str | None = None,
        question_id: str | None = None,
        revision: int | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        seen = self._require_task(user_id, task_id)
        limit = MAX_DESIGN_CHARS if seen.get("mode") == "lead" else MAX_ANSWER_CHARS
        if len((text or "").strip()) + len((reason or "").strip()) > limit:
            raise FlowError(f"Please keep your answer under {limit:,} characters.", "bad_request", 400)
        if len((selected_option or "").strip()) > MAX_ANSWER_CHARS:
            raise FlowError("That option is too long.", "bad_request", 400)

        async with self._task_lock(task_id):
            current = self._require_task(user_id, task_id)
            if (current["state"], current.get("prompt")) != (seen["state"], seen.get("prompt")):
                return self.format_task(user_id, current)
            return await self._submit_answer(
                user_id,
                task_id,
                text,
                skip=skip,
                fill_gaps=fill_gaps,
                selected_option=selected_option,
                option_id=option_id,
                reason=reason,
                action=action,
                question_id=question_id,
                revision=revision,
                event_id=event_id,
            )

    async def _submit_lesson_answer(
        self,
        user_id: str,
        row: dict[str, Any],
        *,
        text: str,
        skip: bool,
        option_id: str | None,
        action: str | None,
        question_id: str | None,
        revision: int | None,
        event_id: str | None,
    ) -> dict[str, Any]:
        task_id = row["id"]
        lesson = row.get("lesson")
        sid = row.get("skill") or "other"
        dialogue = list(row.get("dialogue") or [])
        resolved_action = "skip" if skip else (action or "answer").strip().lower()
        skills_context, known_skill_ids = self._teaching_skill_context(user_id)

        try:
            updated_lesson, status, evidence_event = await teaching_engine.apply_lesson_action(
                lesson,
                task_text=row["text"],
                text=text,
                action=resolved_action,
                option_id=option_id,
                question_id=question_id,
                revision=revision,
                event_id=event_id,
                generate_json=self._teaching_generate_json,
                assess_response=self._teaching_assess,
                skills_context=skills_context,
                known_skill_ids=known_skill_ids,
            )
        except ValueError as exc:
            raise FlowError(str(exc), "bad_request", 400) from exc
        except teaching_engine.TeachingError as exc:
            failed_lesson = dict(lesson)
            failed_lesson["error"] = str(exc)
            updated = self.store.update_task(
                user_id,
                task_id,
                {"lesson": failed_lesson, "notice": str(exc)},
                expected_state="collecting",
            )
            return self.format_task(user_id, updated or self._require_task(user_id, task_id))

        moved = self._moved_on(user_id, row)
        if moved is not None:
            return moved

        if status in {"duplicate", "stale"}:
            return self.format_task(user_id, self._require_task(user_id, task_id))

        if evidence_event is not None:
            if isinstance(evidence_event.get("skipped_concepts"), list):
                for item in evidence_event["skipped_concepts"]:
                    cid = str(item.get("concept_id") or "")
                    if cid:
                        if cid not in CONCEPT_NODES:
                            parent_sub = infer_parent_subtopic(cid, str(item.get("skill_name") or ""), row["text"])
                            self.store.register_concept_node(
                                user_id,
                                cid,
                                str(item.get("skill_name") or cid.replace("_", " ").title()),
                                parent_id=parent_sub,
                            )
                        self.store.add_concept_log(
                            user_id,
                            cid,
                            attribution=str(item.get("attribution") or "ai"),
                            accepted=False,
                            assistance_level=str(item.get("assistance_level") or "ai_resolved"),
                            mode=str(item.get("mode") or row.get("mode") or "lead"),
                            attempt=int(item.get("attempt") or 1),
                            pending_retry=False,
                            task_id=task_id,
                            task_title=str(item.get("task_title") or row["text"][:120]),
                            decision_id=str(item.get("decision_id") or ""),
                            question=str(item.get("question") or ""),
                            user_answer=str(item.get("user_answer") or ""),
                            objective=str(item.get("objective") or ""),
                            feedback=str(item.get("feedback") or ""),
                        )
            else:
                if (
                    sid != "other"
                    and not bool(evidence_event.get("pending_retry"))
                    and not bool(evidence_event.get("skip_legacy_evidence"))
                ):
                    self.store.add_evidence(
                        user_id,
                        sid,
                        "design",
                        float(evidence_event["score"]),
                        hints=int(evidence_event["hints"]),
                        task_id=task_id,
                        note=str(evidence_event["note"]),
                    )
                cid = str(evidence_event.get("concept_id") or resolve_concept_id(str(evidence_event.get("skill_id") or sid)))
                if cid:
                    if cid not in CONCEPT_NODES:
                        parent_sub = infer_parent_subtopic(cid, str(evidence_event.get("skill_name") or ""), row["text"])
                        self.store.register_concept_node(
                            user_id,
                            cid,
                            str(evidence_event.get("skill_name") or cid.replace("_", " ").title()),
                            parent_id=parent_sub,
                        )
                    self.store.add_concept_log(
                        user_id,
                        cid,
                        attribution=str(evidence_event.get("attribution") or "ai"),
                        accepted=bool(evidence_event.get("accepted")),
                        assistance_level=str(evidence_event.get("assistance_level") or "none"),
                        mode=str(evidence_event.get("mode") or row.get("mode") or "lead"),
                        attempt=int(evidence_event.get("attempt") or 1),
                        pending_retry=bool(evidence_event.get("pending_retry")),
                        task_id=task_id,
                        task_title=str(evidence_event.get("task_title") or row["text"][:120]),
                        decision_id=str(evidence_event.get("decision_id") or ""),
                        question=str(evidence_event.get("question") or ""),
                        user_answer=str(evidence_event.get("user_answer") or ""),
                        objective=str(evidence_event.get("objective") or ""),
                        feedback=str(evidence_event.get("feedback") or ""),
                    )

        clean_text = (text or "").strip()
        if resolved_action == "skip":
            dialogue = _append_dialogue(dialogue, "system", "note", "Ended learning early; AI filled remaining decisions.")
        elif resolved_action in {"uncertainty", "clarification", "question_feedback"}:
            dialogue = _append_dialogue(dialogue, "user", resolved_action, clean_text or resolved_action)
        elif resolved_action != "retry":
            entry_text = clean_text or (f"Option {option_id}" if option_id else "")
            if entry_text:
                dialogue = _append_dialogue(
                    dialogue,
                    "user",
                    row.get("mode") or "lead",
                    entry_text,
                    score=(float(evidence_event["score"]) if evidence_event is not None else None),
                )
        if updated_lesson.get("feedback"):
            dialogue = _append_dialogue(dialogue, "coach", "feedback", str(updated_lesson["feedback"]))

        next_dec = teaching_engine.current_decision(updated_lesson)
        next_prompt = {
            "kind": row.get("mode") or "lead",
            "question": next_dec.question if next_dec is not None else "Lesson complete.",
            "options": [o.text for o in next_dec.options] if (row.get("mode") == "assist" and next_dec is not None) else [],
            "expected_key_point": (
                "; ".join(next_dec.rubric)
                if next_dec is not None and next_dec.rubric
                else (next_dec.objective if next_dec is not None else "")
            ),
            "missing_items": [],
            "checklist": None,
            "can_fill_gaps": False,
            "can_skip": row.get("mode") == "assist",
            "lesson_title": (
                (updated_lesson.get("plan") or {}).get("title")
                if isinstance(updated_lesson.get("plan"), dict)
                else None
            ),
            "mock": self.settings.kalo_mock,
        }

        if status == "released":
            lesson_section = teaching_engine.lesson_brief_section(updated_lesson)
            brief = build_brief(
                row.get("mode") or "lead",
                row["text"],
                lesson_section=lesson_section,
                high_risk=_needs_approval(row),
            )
            return await self._execute_runner(
                user_id,
                row,
                brief,
                extra_updates={
                    "lesson": updated_lesson,
                    "dialogue": dialogue,
                    "prompt": None,
                    "notice": updated_lesson.get("feedback") or None,
                },
            )

        updated = self.store.update_task(
            user_id,
            task_id,
            {
                "state": "collecting",
                "lesson": updated_lesson,
                "dialogue": dialogue,
                "prompt": next_prompt,
                "hints_used": int(row.get("hints_used") or 0) + (1 if resolved_action in {"uncertainty", "clarification"} else 0),
                "notice": updated_lesson.get("error"),
            },
            expected_state="collecting",
        )
        return self.format_task(user_id, updated or self._require_task(user_id, task_id))

    async def _submit_answer(
        self,
        user_id: str,
        task_id: str,
        text: str = "",
        *,
        skip: bool = False,
        fill_gaps: bool = False,
        selected_option: str | None = None,
        option_id: str | None = None,
        reason: str | None = None,
        action: str | None = None,
        question_id: str | None = None,
        revision: int | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        state = row["state"]
        sid = row.get("skill") or "other"
        dialogue = list(row.get("dialogue") or [])
        prompt = row.get("prompt") or {}
        clean_text = (text or "").strip()

        # Structured QnA teaching lesson active in collecting state (never touches awaiting_approval/explain).
        clean_opt_upper = (option_id or "").strip().upper()
        is_structured_lesson_turn = bool(
            action is not None
            or question_id is not None
            or revision is not None
            or event_id is not None
            or clean_opt_upper in {"A", "B", "C", "D"}
        )
        if state == "collecting" and isinstance(row.get("lesson"), dict) and is_structured_lesson_turn:
            return await self._submit_lesson_answer(
                user_id,
                row,
                text=clean_text,
                skip=skip,
                option_id=option_id,
                action=action,
                question_id=question_id,
                revision=revision,
                event_id=event_id,
            )

        # 1. Level check (or self-rating skip)
        if state == "needs_level":
            if skip:
                dialogue = _append_dialogue(dialogue, "system", "note", "Skipped the quick check.")
                row["skipped_question"] = True
                row["needs_self_rating"] = False
                return await self._apply_decision(
                    user_id,
                    row,
                    extra_updates={
                        "skipped_question": True,
                        "needs_self_rating": False,
                        "dialogue": dialogue,
                    },
                )

            if not clean_text:
                raise FlowError("Please enter an answer or click skip.", "bad_request", 400)

            question = str(prompt.get("question") or "")
            expected = str(prompt.get("expected_key_point") or "")
            score: float | None = None
            notice = row.get("notice")
            try:
                score = await sarvam_prism.score_answer(
                    question,
                    expected,
                    clean_text,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                )
            except Exception:
                score = None
            moved = self._moved_on(user_id, row)
            if moved is not None:
                return moved

            if score is None:
                notice = UNSCORED_NOTICE
            elif sid != "other":
                self.store.add_evidence(
                    user_id,
                    sid,
                    "explain",
                    score,
                    hints=0,
                    task_id=task_id,
                    note="level_check",
                )

            dialogue = _append_dialogue(dialogue, "user", "level", clean_text, score=score)
            row["answered_question"] = True
            row["needs_self_rating"] = False
            return await self._apply_decision(
                user_id,
                row,
                extra_updates={
                    "answered_question": True,
                    "needs_self_rating": False,
                    "dialogue": dialogue,
                    "notice": notice,
                },
            )

        # 2. Collecting (assist)
        if state == "collecting" and row.get("mode") == "assist":
            if skip:
                dialogue = _append_dialogue(dialogue, "system", "note", "Skipped the decision question.")
                brief = build_brief("assist", row["text"], decision_text="", high_risk=_needs_approval(row))
                return await self._execute_runner(user_id, row, brief, extra_updates={"dialogue": dialogue})

            clean_option = (selected_option or "").strip()
            clean_option_id = (option_id or "").strip()
            clean_reason = (reason or "").strip()
            suggested_options = prompt.get("options") or []

            if not clean_option and clean_option_id.startswith("opt_"):
                try:
                    idx = int(clean_option_id.split("_", 1)[1])
                    if 0 <= idx < len(suggested_options):
                        clean_option = str(suggested_options[idx]).strip()
                except ValueError:
                    pass

            if clean_option and suggested_options:
                user_lang = self.get_user_language(user_id)
                if user_lang != "en-IN":
                    from sarvam.translate import get_cached_translation

                    for opt in suggested_options:
                        eng_opt = str(opt).strip()
                        cached_tr = get_cached_translation(eng_opt, user_lang)
                        if cached_tr and clean_option.casefold() == cached_tr.strip().casefold():
                            clean_option = eng_opt
                            break

            if not clean_option and clean_text:
                user_lang = self.get_user_language(user_id)
                from sarvam.translate import get_cached_translation

                for opt in suggested_options:
                    eng_opt = str(opt).strip()
                    if clean_text.casefold() == eng_opt.casefold():
                        clean_option = eng_opt
                        clean_reason = ""
                        break
                    if user_lang != "en-IN":
                        cached_tr = get_cached_translation(eng_opt, user_lang)
                        if cached_tr and clean_text.casefold() == cached_tr.strip().casefold():
                            clean_option = eng_opt
                            clean_reason = ""
                            break

            if clean_option:
                decision_text = clean_option if not clean_reason else f"{clean_option}\nReason: {clean_reason}"
                brief = build_brief("assist", row["text"], decision_text=decision_text, high_risk=_needs_approval(row))
                score = None
                notice = row.get("notice")
                if clean_reason:
                    question = str(prompt.get("question") or "")
                    expected = str(prompt.get("expected_key_point") or "")

                    async def _safe_score() -> float | None:
                        try:
                            return await sarvam_prism.score_answer(
                                question,
                                expected,
                                clean_reason,
                                settings=self.settings,
                                usage_hook=self._usage_hook,
                            )
                        except Exception:
                            return None

                    draft_dialogue = _append_dialogue(dialogue, "user", "assist", decision_text, score=None)
                    score, _ = await asyncio.gather(
                        _safe_score(),
                        self._execute_runner(
                            user_id,
                            row,
                            brief,
                            extra_updates={"dialogue": draft_dialogue},
                        ),
                    )
                    if score is not None and sid != "other":
                        self.store.add_evidence(
                            user_id,
                            sid,
                            "design",
                            score,
                            hints=0,
                            task_id=task_id,
                            note="assist_decision_reason",
                        )
                    latest = self._require_task(user_id, task_id)
                    final_dialogue = [dict(entry) for entry in latest.get("dialogue") or []]
                    for entry in reversed(final_dialogue):
                        if entry.get("kind") == "assist" and entry.get("text") == decision_text:
                            entry["score"] = score
                            break
                    updates: dict[str, Any] = {"dialogue": final_dialogue}
                    if score is None and not latest.get("notice"):
                        updates["notice"] = UNSCORED_NOTICE
                    updated = self.store.update_task(user_id, task_id, updates)
                    return self.format_task(user_id, updated)

                dialogue = _append_dialogue(dialogue, "user", "assist", decision_text, score=None)
                return await self._execute_runner(
                    user_id,
                    row,
                    brief,
                    extra_updates={"dialogue": dialogue, "notice": notice},
                )

            if not clean_text:
                raise FlowError("Please enter your decision or click skip.", "bad_request", 400)

            question = str(prompt.get("question") or "")
            expected = str(prompt.get("expected_key_point") or "")
            score = None
            notice = row.get("notice")
            try:
                score = await sarvam_prism.score_answer(
                    question,
                    expected,
                    clean_text,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                )
            except Exception:
                score = None
            moved = self._moved_on(user_id, row)
            if moved is not None:
                return moved

            if score is None:
                notice = UNSCORED_NOTICE
            elif sid != "other":
                self.store.add_evidence(
                    user_id,
                    sid,
                    "design",
                    score,
                    hints=0,
                    task_id=task_id,
                    note="assist_decision",
                )

            dialogue = _append_dialogue(dialogue, "user", "assist", clean_text, score=score)
            brief = build_brief("assist", row["text"], decision_text=clean_text, high_risk=_needs_approval(row))
            return await self._execute_runner(
                user_id,
                row,
                brief,
                extra_updates={"dialogue": dialogue, "notice": notice},
            )

        # 3. Collecting (lead)
        if state == "collecting" and row.get("mode") == "lead":
            hints_used = int(row.get("hints_used") or 0)
            checklist = row.get("checklist")
            prev_design = (row.get("design_text") or "").strip()

            if fill_gaps:
                if hints_used < 2:
                    raise FlowError(
                        "Fill the gaps is offered after 2 hints.",
                        "invalid_transition",
                        400,
                    )
                if clean_text and clean_text not in prev_design:
                    prev_design = f"{prev_design}\n{clean_text}".strip()
                    dialogue = _append_dialogue(dialogue, "user", "lead", clean_text)
                if isinstance(checklist, dict) and sid != "other":
                    covered = sum(1 for k in DESIGN_KEYS if checklist.get(k))
                    self.store.add_evidence(
                        user_id,
                        sid,
                        "design",
                        covered / 4.0,
                        hints=hints_used,
                        task_id=task_id,
                        note="lead_fill_gaps",
                    )
                dialogue = _append_dialogue(
                    dialogue,
                    "system",
                    "note",
                    "Kalo filled the remaining design gaps and started the task.",
                )
                filled_design = (
                    f"{prev_design}\n\n[Remaining gaps filled by Kalo based on task requirements.]"
                    if prev_design
                    else "[Kalo filled the design gaps based on task requirements.]"
                )
                brief = build_brief(
                    "lead",
                    row["text"],
                    design_text=filled_design,
                    high_risk=_needs_approval(row),
                )
                return await self._execute_runner(
                    user_id,
                    row,
                    brief,
                    extra_updates={
                        "dialogue": dialogue,
                        "design_text": filled_design,
                        "prompt": None,
                    },
                )

            if skip:
                raise FlowError(
                    "Use 'Just do it' to switch out of You lead mode.",
                    "invalid_transition",
                    400,
                )

            if not clean_text:
                raise FlowError("Please describe your design.", "bad_request", 400)

            if prev_design and prev_design in clean_text:
                combined_design = clean_text
            elif clean_text in prev_design:
                combined_design = prev_design
            else:
                combined_design = f"{prev_design}\n{clean_text}".strip()
            if len(combined_design) > MAX_DESIGN_CHARS:
                raise FlowError(
                    f"Please keep the whole design under {MAX_DESIGN_CHARS:,} characters.",
                    "bad_request",
                    400,
                )
            dialogue = _append_dialogue(dialogue, "user", "lead", clean_text)

            new_checklist: dict[str, bool] | None = None
            try:
                new_checklist = await sarvam_prism.check_design(
                    row["text"],
                    combined_design,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                )
            except Exception:
                new_checklist = None
            moved = self._moved_on(user_id, row)
            if moved is not None:
                return moved

            if new_checklist is None:
                # Fail soft: do not score as 0, do not block the task.
                brief = build_brief(
                    "lead",
                    row["text"],
                    design_text=combined_design,
                    high_risk=_needs_approval(row),
                )
                return await self._execute_runner(
                    user_id,
                    row,
                    brief,
                    extra_updates={
                        "dialogue": dialogue,
                        "design_text": combined_design,
                        "notice": UNSCORED_NOTICE,
                        "prompt": None,
                    },
                )

            missing = [k for k in DESIGN_KEYS if not new_checklist.get(k)]
            if not missing:
                if sid != "other":
                    self.store.add_evidence(
                        user_id,
                        sid,
                        "design",
                        1.0,
                        hints=hints_used,
                        task_id=task_id,
                        note="lead_complete",
                    )
                brief = build_brief(
                    "lead",
                    row["text"],
                    design_text=combined_design,
                    high_risk=_needs_approval(row),
                )
                return await self._execute_runner(
                    user_id,
                    row,
                    brief,
                    extra_updates={
                        "dialogue": dialogue,
                        "design_text": combined_design,
                        "checklist": new_checklist,
                        "prompt": None,
                    },
                )

            if hints_used < 2:
                hints_used += 1
                hint_text, hint_mock = await self._lead_hint(sid, row["text"], combined_design, missing)
            else:
                pretty_missing = ", ".join(item.replace("_", " ") for item in missing)
                hint_text = (
                    f"Still missing: {pretty_missing}. Add it, or choose Fill the gaps and I'll complete the rest."
                )
                hint_mock = False
            dialogue = _append_dialogue(dialogue, "coach", "hint", hint_text)
            lead_prompt = self._lead_prompt(
                question=hint_text,
                checklist=new_checklist,
                missing_items=missing,
                hints_used=hints_used,
                is_mock=hint_mock,
            )
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "collecting",
                    "hints_used": hints_used,
                    "design_text": combined_design,
                    "checklist": new_checklist,
                    "dialogue": dialogue,
                    "prompt": lead_prompt,
                },
            )
            return self.format_task(user_id, updated)

        # 4. Explain-back after result
        if state == "explain":
            skill_after = self.get_skill_object(user_id, sid) if sid != "other" else None
            if skip:
                dialogue = _append_dialogue(dialogue, "system", "note", "Skipped explain-back.")
                updated = self.store.update_task(
                    user_id,
                    task_id,
                    {
                        "state": "done",
                        "dialogue": dialogue,
                        "prompt": None,
                        "skill_after": skill_after,
                    },
                )
                return self.format_task(user_id, updated)

            if not clean_text:
                raise FlowError("Please enter your explanation or click skip.", "bad_request", 400)

            question = str(prompt.get("question") or "")
            expected = str(prompt.get("expected_key_point") or "")
            score = None
            notice = row.get("notice")
            try:
                score = await sarvam_prism.score_answer(
                    question,
                    expected,
                    clean_text,
                    settings=self.settings,
                    usage_hook=self._usage_hook,
                )
            except Exception:
                score = None
            moved = self._moved_on(user_id, row)
            if moved is not None:
                return moved

            if score is None:
                notice = UNSCORED_NOTICE
            elif sid != "other":
                self.store.add_evidence(
                    user_id,
                    sid,
                    "explain",
                    score,
                    hints=0,
                    task_id=task_id,
                    note="explain_back",
                )
                skill_after = self.get_skill_object(user_id, sid)

            dialogue = _append_dialogue(dialogue, "user", "explain", clean_text, score=score)
            updated = self.store.update_task(
                user_id,
                task_id,
                {
                    "state": "done",
                    "dialogue": dialogue,
                    "prompt": None,
                    "notice": notice,
                    "skill_after": skill_after,
                },
            )
            return self.format_task(user_id, updated)

        raise FlowError(f"Cannot submit an answer in state '{state}'.", "invalid_transition", 400)

    def set_deadline(self, user_id: str, task_id: str, hours_left: float | None) -> dict[str, Any]:
        import math

        row = self._require_task(user_id, task_id)
        if row["state"] not in PRE_RUN_STATES:
            raise FlowError("Cannot change deadline once the task is running or finished.", "invalid_transition", 400)
        if hours_left is not None and (not math.isfinite(hours_left) or hours_left < 0):
            raise FlowError("Deadline hours_left must be a non-negative finite number.", "bad_request", 400)

        row["hours_left"] = float(hours_left) if hours_left is not None else None
        row["just_do_it"] = False
        outcome, rule, reason, inputs = self._evaluate_rule(user_id, row)
        sid = row.get("skill") or "other"
        updates: dict[str, Any] = {
            "hours_left": row["hours_left"],
            "just_do_it": False,
            "rule": rule,
            "reason": reason,
            "brief": None,
            "error": None,
        }
        if outcome == "ask_skill":
            top_options = row.get("top_skills") or []
            updates.update(
                {
                    "state": "needs_skill",
                    "mode": None,
                    "suggested_mode": None,
                    "needs_self_rating": False,
                    "prompt": {
                        "kind": "skill",
                        "question": "Which skill matters most for this task?",
                        "options": top_options,
                        "expected_key_point": None,
                        "missing_items": [],
                        "checklist": None,
                        "can_fill_gaps": False,
                        "can_skip": False,
                        "mock": self.settings.kalo_mock,
                    },
                }
            )
        elif outcome == "ask_level":
            has_rating = self.store.has_self_rating(user_id, sid)
            times_done = int(self.store.assess_skill(user_id, sid)["times_done"])
            if not has_rating and times_done == 0:
                prompt = {
                    "kind": "self_rating",
                    "question": f"How familiar are you with {skill_label(sid)} right now?",
                    "options": ["New", "Some", "Confident"],
                    "expected_key_point": None,
                    "missing_items": [],
                    "checklist": None,
                    "can_fill_gaps": False,
                    "can_skip": True,
                    "mock": False,
                }
                needs_rating = True
            else:
                q_text, key_point = LEVEL_FALLBACKS.get(
                    sid,
                    LEVEL_FALLBACKS.get("other", ("What is the key concept behind this task?", "Core trade-off.")),
                )
                prompt = {
                    "kind": "level",
                    "question": q_text,
                    "options": [],
                    "expected_key_point": key_point,
                    "missing_items": [],
                    "checklist": None,
                    "can_fill_gaps": False,
                    "can_skip": True,
                    "mock": self.settings.kalo_mock,
                }
                needs_rating = False
            updates.update(
                {
                    "state": "needs_level",
                    "mode": None,
                    "suggested_mode": None,
                    "needs_self_rating": needs_rating,
                    "prompt": prompt,
                }
            )
        else:
            updates.update(
                {
                    "state": "decided",
                    "mode": outcome,
                    "suggested_mode": outcome,
                    "needs_self_rating": False,
                    "prompt": None,
                }
            )

        if sid != "other":
            updates["skill_before"] = self.get_skill_object(user_id, sid)
        updated = self.store.update_task(user_id, task_id, updates)
        self.store.log_decision(task_id, inputs, outcome, rule)
        return self.format_task(user_id, updated)

    def set_mode(
        self,
        user_id: str,
        task_id: str,
        mode: str | None = None,
        *,
        just_do_it: bool = False,
        confirm_high_risk: bool = False,
    ) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        if row["state"] not in PRE_RUN_STATES:
            raise FlowError("Cannot change mode once the task is running or finished.", "invalid_transition", 400)

        target_mode = "direct" if just_do_it else (mode or "").strip().lower()
        if target_mode not in VALID_MODES:
            raise FlowError("Mode must be 'direct', 'assist', or 'lead'.", "bad_request", 400)

        if _needs_approval(row) and not just_do_it and target_mode in {"assist", "lead"} and not confirm_high_risk:
            raise FlowError(
                "This task is high risk. Confirm before switching away from Direct."
                if row.get("high_risk")
                else "The risk of this task was not checked. Confirm before switching away from Direct.",
                "confirmation_required",
                409,
            )

        is_just_do_it = bool(just_do_it or target_mode == "direct")
        reason = (
            "You asked me to just do it."
            if is_just_do_it
            else f"You switched this task to {MODE_LABELS[target_mode]}."
        )
        inputs = self._build_inputs(user_id, row)
        inputs["just_do_it"] = is_just_do_it

        updated = self.store.update_task(
            user_id,
            task_id,
            {
                "state": "decided",
                "mode": target_mode,
                "rule": "override",
                "reason": reason,
                "just_do_it": is_just_do_it,
                "brief": None,
                "prompt": None,
                "needs_self_rating": False,
                "error": None,
            },
        )
        self.store.log_decision(task_id, inputs, target_mode, "override", overridden_to=target_mode)
        return self.format_task(user_id, updated)

    async def set_risk(self, user_id: str, task_id: str, high_risk: bool) -> dict[str, Any]:
        row = self._require_task(user_id, task_id)
        if row["state"] not in PRE_RUN_STATES:
            raise FlowError("Cannot change risk after the task has started.", "invalid_transition", 400)

        if high_risk:
            row["high_risk"] = True
            row["risk_reason"] = "marked high risk by you"
            row["user_lowered_risk"] = False
        else:
            row["high_risk"] = False
            row["risk_reason"] = None
            row["user_lowered_risk"] = True
        row["risk_unknown"] = False

        return await self._apply_decision(
            user_id,
            row,
            extra_updates={
                "high_risk": row["high_risk"],
                "risk_reason": row["risk_reason"],
                "user_lowered_risk": row["user_lowered_risk"],
                "risk_unknown": False,
            },
        )

    def preview_deadline(self, user_id: str, task_id: str, hours_left: float | None) -> dict[str, Any]:
        """Pure rule preview: NO SQLite writes, NO model calls."""
        row = self._require_task(user_id, task_id)
        checked_hours = None if hours_left is None else max(0.0, float(hours_left))
        outcome, rule, reason, _inputs = self._evaluate_rule(
            user_id,
            row,
            hours_left_override=checked_hours,
        )
        return {
            "task_id": task_id,
            "hours_left": checked_hours,
            "outcome": outcome,
            "mode": outcome,
            "rule": rule,
            "reason": reason,
        }
