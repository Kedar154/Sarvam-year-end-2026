"""Tests for Kalo's 3-level Skill Knowledge Graph, per-concept logs, Elo, and attribution rules."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import create_app
from config import Settings
from engine.knowledge_graph import (
    ASSISTANCE_AI_RESOLVED,
    ASSISTANCE_EXPLANATION,
    ASSISTANCE_HINT,
    ASSISTANCE_NONE,
    ATTRIBUTION_AI,
    ATTRIBUTION_ASSISTED,
    ATTRIBUTION_EXPOSURE,
    ATTRIBUTION_SOLO,
    CONCEPT_NODES,
    DEFAULT_ELO,
    DOMAIN_IDS,
    build_knowledge_graph_payload,
    classify_attribution,
    compute_concept_metrics,
    curated_catalogue_for_planner,
    derive_assistance_level,
    get_concept_path,
    infer_parent_subtopic,
    resolve_concept_id,
)
from engine.store import Store
from engine.teaching import apply_lesson_action
from flow import FlowService
from sarvam.prism import TagRiskResult


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            kalo_db=str(tmp_path / "kg_api.db"),
            runner="demo",
            kalo_mock=True,
            kalo_public=False,
            sarvam_api_key="sk_test_hidden",
            mcp_token="mcp_test_hidden",
        )
    )


def _mock_tag(skill: str = "caching", prob: float = 0.92) -> TagRiskResult:
    return TagRiskResult(
        skill=skill,
        tag_probability=prob,
        top_skills=[(skill, prob), ("rest_api", 0.05), ("sql", 0.03)],
        harm_probability=0.10,
        prism_high_risk=False,
        ok=True,
        error=None,
    )


def _sample_lesson(
    mode: str = "lead",
    skill_id: str = "grpo",
    skill_name: str = "GRPO",
    *,
    known_skill: bool = True,
) -> dict:
    return {
        "lesson_id": "lesson-test-1",
        "mode": mode,
        "status": "awaiting_response",
        "revision": 1,
        "known_skills": {skill_id: known_skill},
        "plan": {
            "title": "Implement GRPO reward normalization",
            "constraints": ["Unit test verifies group normalization"],
            "assumptions": ["Rewards are scalar per completion"],
            "decisions": [
                {
                    "id": "d1",
                    "component": "Advantage Estimator",
                    "skill_id": skill_id,
                    "skill_name": skill_name,
                    "requirement_excerpt": "Implement GRPO",
                    "objective": "Normalize rewards within each sampled response group without a critic network",
                    "context": "GRPO replaces a separate value model with group-relative baselines.",
                    "explanation": "Subtract the group mean and divide by the group standard deviation.",
                    "example": "For rewards [1, 3, 5], mean is 3 and centered advantages are [-2, 0, 2].",
                    "question": "How should GRPO compute the advantage for each sampled completion?",
                    "options": [
                        {
                            "id": "A",
                            "text": "Subtract the group mean reward and normalize by the group standard deviation.",
                            "acceptable": True,
                            "feedback": "Correct: group-relative normalization removes the need for a value critic.",
                        },
                        {
                            "id": "B",
                            "text": "Train a separate value critic network on every batch step.",
                            "acceptable": False,
                            "feedback": "That describes PPO rather than GRPO; GRPO avoids a separate critic.",
                        },
                        {
                            "id": "C",
                            "text": "Use raw unnormalized rewards directly as policy gradients.",
                            "acceptable": False,
                            "feedback": "Unnormalized rewards cause high variance and unstable updates.",
                        },
                        {
                            "id": "D",
                            "text": "Keep only the lowest-reward completion in each group.",
                            "acceptable": False,
                            "feedback": "Using only the worst completion trains the policy in the wrong direction.",
                        },
                    ],
                    "rubric": ["Uses group mean baseline", "Avoids value critic network"],
                    "default_resolution": "Subtract the group mean reward and divide by group std + 1e-8.",
                },
                {
                    "id": "d2",
                    "component": "KL Penalty",
                    "skill_id": skill_id,
                    "skill_name": skill_name,
                    "requirement_excerpt": "Implement GRPO",
                    "objective": "Keep the updated policy close to the reference policy with a direct KL penalty",
                    "context": "GRPO adds the KL divergence penalty directly into the loss objective.",
                    "explanation": "Add beta * KL(pi_theta || pi_ref) directly to the GRPO loss.",
                    "example": "Set beta=0.04 and compute per-token unbiased KL estimator.",
                    "question": "Where should the KL penalty be applied in GRPO?",
                    "options": [
                        {"id": "A", "text": "Directly in the GRPO loss term against the reference policy.", "acceptable": True, "feedback": "Correct: GRPO applies KL directly in the loss."},
                        {"id": "B", "text": "Omit KL regularization completely.", "acceptable": False, "feedback": "Without KL regularization the policy can drift."},
                        {"id": "C", "text": "Apply KL only during evaluation.", "acceptable": False, "feedback": "KL must constrain training updates."},
                        {"id": "D", "text": "Replace rewards with random noise.", "acceptable": False, "feedback": "Random rewards prevent learning."},
                    ],
                    "rubric": ["Applies KL penalty directly in loss"],
                    "default_resolution": "Add unbiased KL divergence penalty directly to the GRPO loss.",
                },
            ],
        },
        "resolved": {"d2": {"resolution": "Add unbiased KL divergence penalty directly to the GRPO loss.", "source": "user"}},
        "assisted": {},
        "attempts": {},
        "ai_explained": {},
        "contributions": {},
        "feedback": "",
        "error": None,
        "processed_events": [],
    }


def test_curated_taxonomy_is_three_levels_with_post_ai_and_core_domains():
    assert len(DOMAIN_IDS) == 14
    for expected in (
        "ai_engineering",
        "ai_agents",
        "prompt_context",
        "inference_engineering",
        "machine_learning",
        "coding_harnesses",
        "forward_deployed",
        "databases",
        "backend_apis",
        "systems_concurrency",
        "cybersecurity",
        "devops_testing",
        "frontend_ui",
        "blockchain",
    ):
        assert expected in DOMAIN_IDS

    # Every curated node respects depth <= 3 (levels 0, 1, 2)
    assert max(node.level for node in CONCEPT_NODES.values()) == 2
    assert len([n for n in CONCEPT_NODES.values() if n.level == 2]) >= 150

    # Verify key 3-level Post-AI & ML paths
    expected_paths = {
        "grpo": ["machine_learning", "reinforcement_learning", "grpo"],
        "rag_hybrid_search": ["ai_engineering", "rag_retrieval", "rag_hybrid_search"],
        "llm_as_judge_rubrics": ["ai_engineering", "ai_evaluation", "llm_as_judge_rubrics"],
        "mcp_servers_clients": ["ai_agents", "mcp_protocols", "mcp_servers_clients"],
        "context_rot_management": ["prompt_context", "context_design", "context_rot_management"],
        "kv_cache_management": ["inference_engineering", "serving_mechanics", "kv_cache_management"],
        "ttft_itl_tps_metrics": ["inference_engineering", "inference_metrics", "ttft_itl_tps_metrics"],
        "model_versioning_mlflow": ["machine_learning", "mlops_production", "model_versioning_mlflow"],
        "ab_testing_experimentation": ["machine_learning", "data_science_experimentation", "ab_testing_experimentation"],
        "spec_driven_dev": ["coding_harnesses", "harness_discipline", "spec_driven_dev"],
        "customer_schema_audits": ["forward_deployed", "fde_customer_data", "customer_schema_audits"],
        "prompt_injection_defense": ["cybersecurity", "ai_red_teaming", "prompt_injection_defense"],
    }
    for cid, want in expected_paths.items():
        path = get_concept_path(cid)
        assert [step["id"] for step in path] == want
        assert [step["level"] for step in path] == ["0", "1", "2"]

    # Legacy flat skill IDs and Post-AI aliases map cleanly to curated concepts
    assert resolve_concept_id("caching") == "caching_ttl"
    assert resolve_concept_id("sql") == "joins_aggregations"
    assert resolve_concept_id("rag") == "rag_hybrid_search"
    assert resolve_concept_id("mcp") == "mcp_servers_clients"
    assert resolve_concept_id("kv_cache") == "kv_cache_management"

    # Dynamic concepts attach under closest Level-1 subtopic and never exceed depth 3
    parent = infer_parent_subtopic("dpo_beta_tuning", "DPO Beta Tuning", "reinforcement learning preference loss")
    assert parent == "reinforcement_learning"
    dyn_path = get_concept_path("dpo_beta_tuning", {"dpo_beta_tuning": {"name": "DPO Beta Tuning", "parent_id": parent}})
    assert len(dyn_path) == 3
    assert dyn_path[0]["id"] == "machine_learning"
    assert dyn_path[1]["id"] == "reinforcement_learning"
    assert dyn_path[2]["id"] == "dpo_beta_tuning"

    # Planner catalogue covers all 14 domains
    catalogue = curated_catalogue_for_planner()
    assert len(catalogue) == 14


def test_exact_solo_assisted_exposure_ai_attribution_rules():
    # You Lead + 1st try correct + NO explanation shown -> solo (assistance_level=none)
    assert derive_assistance_level(mode="lead", accepted=True, attempt=1, explanation_shown=False) == ASSISTANCE_NONE
    assert classify_attribution(mode="lead", accepted=True, attempt=1, explanation_shown=False) == ATTRIBUTION_SOLO

    # Upfront explanation shown + 1st try correct -> exposure (learning exposure ONLY, NOT solo, NOT assisted!)
    assert derive_assistance_level(mode="lead", accepted=True, attempt=1, explanation_shown=True) == ASSISTANCE_EXPLANATION
    assert classify_attribution(mode="lead", accepted=True, attempt=1, explanation_shown=True) == ATTRIBUTION_EXPOSURE

    # AI explained via clarification/uncertainty + later correct -> exposure (requires fresh question for mastery)
    assert classify_attribution(mode="lead", accepted=True, attempt=1, ai_explained=True) == ATTRIBUTION_EXPOSURE
    assert classify_attribution(mode="assist", accepted=True, attempt=1, ai_explained=True) == ATTRIBUTION_EXPOSURE

    # You Lead + 2nd try correct (after hint ONLY, no concept explanation) -> assisted
    assert derive_assistance_level(mode="lead", accepted=True, attempt=2, explanation_shown=False) == ASSISTANCE_HINT
    assert classify_attribution(mode="lead", accepted=True, attempt=2, explanation_shown=False) == ATTRIBUTION_ASSISTED

    # Assist mode without upfront explanation + correct -> assisted
    assert classify_attribution(mode="assist", accepted=True, attempt=1, explanation_shown=False) == ATTRIBUTION_ASSISTED
    assert classify_attribution(mode="partial_assist", accepted=True, attempt=1, explanation_shown=False) == ATTRIBUTION_ASSISTED

    # Incorrect on 2nd try (either mode) -> ai (ai_resolved)
    assert derive_assistance_level(mode="lead", accepted=False, attempt=2) == ASSISTANCE_AI_RESOLVED
    assert classify_attribution(mode="lead", accepted=False, attempt=2) == ATTRIBUTION_AI
    assert classify_attribution(mode="assist", accepted=False, attempt=2) == ATTRIBUTION_AI

    # Skipped -> ai
    assert classify_attribution(mode="lead", accepted=False, attempt=1, skipped=True) == ATTRIBUTION_AI


def test_exposure_gives_zero_elo_gain_and_requires_fresh_question():
    exposure_only = [
        {
            "id": 1,
            "task_id": "t-exp-1",
            "task_title": "First GRPO task",
            "decision_id": "d1",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "assistance_level": ASSISTANCE_EXPLANATION,
            "attribution": ATTRIBUTION_EXPOSURE,
            "objective": "Normalize rewards within each sampled group",
            "user_answer": "Subtract group mean and divide by group std",
            "created_at": "2026-12-27T10:00:00+00:00",
        }
    ]
    m = compute_concept_metrics(exposure_only)
    assert m["exposure_count"] == 1
    assert m["solo_count"] == 0
    assert m["assisted_count"] == 0
    assert m["elo"] == DEFAULT_ELO  # ZERO Elo gain from answering after seeing an explanation
    assert m["needs_fresh_question"] is True
    assert m["assessment"]["status"] == "learning_exposure"
    assert "[E1]" in m["what_user_knows"]
    assert "fresh unaided question" in m["what_user_knows"].lower()

    # Adding a hint-assisted answer afterwards STILL must NOT clear needs_fresh_question when solo_count == 0
    exposure_then_hint = exposure_only + [
        {
            "id": 2,
            "task_id": "t-hint-2",
            "task_title": "Second GRPO task",
            "decision_id": "d2",
            "mode": "lead",
            "attempt": 2,
            "accepted": True,
            "assistance_level": ASSISTANCE_HINT,
            "attribution": ATTRIBUTION_ASSISTED,
            "objective": "KL regularization in GRPO",
            "user_answer": "Add KL divergence directly to the policy loss",
            "created_at": "2026-12-27T11:00:00+00:00",
        }
    ]
    m_hint = compute_concept_metrics(exposure_then_hint)
    assert m_hint["solo_count"] == 0
    assert m_hint["assisted_count"] == 1
    assert m_hint["needs_fresh_question"] is True

    # Only an independent solo success clears needs_fresh_question
    then_solo = exposure_then_hint + [
        {
            "id": 3,
            "task_id": "t-solo-3",
            "task_title": "Third GRPO task",
            "decision_id": "d3",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "assistance_level": ASSISTANCE_NONE,
            "attribution": ATTRIBUTION_SOLO,
            "objective": "Group-relative advantage estimation",
            "user_answer": "Center each completion reward by the group mean and divide by std",
            "created_at": "2026-12-27T12:00:00+00:00",
        }
    ]
    m_solo = compute_concept_metrics(then_solo)
    assert m_solo["solo_count"] == 1
    assert m_solo["needs_fresh_question"] is False


def test_confidence_and_counts_resist_100x_identical_replay_and_parent_union_tasks():
    repeated_100 = [
        {
            "id": i,
            "task_id": "same-task-1",
            "task_title": "Single GRPO task",
            "decision_id": "d1",
            "attribution": ATTRIBUTION_SOLO,
            "assistance_level": ASSISTANCE_NONE,
            "accepted": True,
            "mode": "lead",
            "attempt": 1,
            "objective": "Group-relative advantage normalization",
            "user_answer": "Subtract the group mean and divide by group std",
            "created_at": f"2026-12-27T10:00:{i % 60:02d}+00:00",
        }
        for i in range(100)
    ]
    m_replay = compute_concept_metrics(repeated_100)
    # Must NOT inflate counts, Elo, or confidence!
    assert m_replay["solo_count"] == 1
    assert m_replay["total_interactions"] == 1
    assert m_replay["duplicates_ignored"] == 99
    assert m_replay["distinct_tasks"] == 1
    assert m_replay["confidence"] <= 0.42
    m_single = compute_concept_metrics(repeated_100[:1])
    assert m_replay["elo"] == m_single["elo"]

    # Parent node distinct_tasks MUST be a true set union (1 task covering 2 sibling concepts == 1 task, NOT 2!)
    shared_task_graph = build_knowledge_graph_payload(
        {
            "grpo": [
                {
                    "id": 1,
                    "task_id": "shared-rl-task",
                    "task_title": "RL post-training comparison",
                    "decision_id": "d1",
                    "attribution": ATTRIBUTION_SOLO,
                    "accepted": True,
                    "user_answer": "Use group-relative baseline without critic",
                    "created_at": "2026-12-27T10:00:00+00:00",
                }
            ],
            "ppo_policy_gradients": [
                {
                    "id": 2,
                    "task_id": "shared-rl-task",
                    "task_title": "RL post-training comparison",
                    "decision_id": "d2",
                    "attribution": ATTRIBUTION_SOLO,
                    "accepted": True,
                    "user_answer": "Clip importance sampling ratio to stabilize actor updates",
                    "created_at": "2026-12-27T10:05:00+00:00",
                }
            ],
        }
    )
    by_id = {n["id"]: n for n in shared_task_graph["nodes"]}
    assert by_id["grpo"]["distinct_tasks"] == 1
    assert by_id["ppo_policy_gradients"]["distinct_tasks"] == 1
    assert by_id["reinforcement_learning"]["distinct_tasks"] == 1
    assert by_id["machine_learning"]["distinct_tasks"] == 1
    assert shared_task_graph["summary"]["distinct_tasks"] == 1
    assert by_id["reinforcement_learning"]["confidence"] <= 0.42

    multi_task = [
        {
            "id": i,
            "task_id": f"distinct-task-{i}",
            "task_title": f"Task {i}",
            "decision_id": f"d{i}",
            "attribution": ATTRIBUTION_SOLO,
            "accepted": True,
            "mode": "lead",
            "attempt": 1,
            "objective": f"Task {i} design",
            "user_answer": f"Concrete answer for task {i} applying group normalization",
            "created_at": f"2026-12-2{min(8, i + 1)}T10:00:00+00:00",
        }
        for i in range(5)
    ]
    m_multi = compute_concept_metrics(multi_task)
    assert m_multi["distinct_tasks"] == 5
    assert m_multi["confidence"] > m_replay["confidence"]
    assert "Concrete answer for task 4" in m_multi["what_user_knows"]
    assert "[E5]" in m_multi["what_user_knows"]


def test_evidence_linked_assessment_tracks_mistake_resolution():
    progression = [
        {
            "id": 1,
            "task_id": "task-1",
            "task_title": "Initial GRPO attempt",
            "decision_id": "d1",
            "mode": "lead",
            "attempt": 1,
            "accepted": False,
            "assistance_level": ASSISTANCE_NONE,
            "attribution": ATTRIBUTION_AI,
            "pending_retry": True,
            "objective": "Advantage baseline selection",
            "user_answer": "Train a separate value critic network",
            "feedback": "Confused PPO critic with GRPO group baseline",
            "created_at": "2026-12-26T10:00:00+00:00",
        },
        {
            "id": 2,
            "task_id": "task-2",
            "task_title": "Fresh GRPO task",
            "decision_id": "d1",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "assistance_level": ASSISTANCE_NONE,
            "attribution": ATTRIBUTION_SOLO,
            "pending_retry": False,
            "objective": "Advantage baseline selection",
            "user_answer": "Subtract the mean reward across the sampled group and divide by std",
            "created_at": "2026-12-27T10:00:00+00:00",
        },
    ]
    m = compute_concept_metrics(progression)
    assert m["assessment"]["status"] == "independent_mastery"
    assert m["assessment"]["active_gaps"] == []
    assert len(m["assessment"]["resolved_gaps"]) == 1
    assert m["assessment"]["resolved_gaps"][0]["from_ref"] == "E1"
    assert m["assessment"]["resolved_gaps"][0]["resolved_by"] == "E2"
    assert len(m["assessment"]["evidence_refs"]) == 2
    assert "[E2]" in m["what_user_knows"]
    assert "Resolved earlier mistakes" in m["what_user_mistakes"]


def test_elo_confidence_text_estimations_and_parent_rollups():
    # 1st try wrong in You Lead sets assisted[d1]=True, which keeps explanation hidden? No:
    # Check our existing solo/assisted/ai log test uses distinct task_ids so confidence grows across 2 tasks.
    solo_logs = [
        {
            "id": 1,
            "task_id": "t-solo-1",
            "task_title": "GRPO Advantage",
            "attribution": ATTRIBUTION_SOLO,
            "accepted": True,
            "mode": "lead",
            "attempt": 1,
            "objective": "Group-relative advantage normalization",
            "user_answer": "Subtract group mean and divide by std",
            "created_at": "2026-12-26T10:00:00+00:00",
        },
        {
            "id": 2,
            "task_id": "t-solo-2",
            "task_title": "GRPO KL Loss",
            "attribution": ATTRIBUTION_SOLO,
            "accepted": True,
            "mode": "lead",
            "attempt": 1,
            "objective": "KL penalty placement in GRPO loss",
            "user_answer": "Add KL directly to the loss term",
            "created_at": "2026-12-27T10:00:00+00:00",
        },
    ]
    assisted_logs = [
        {
            "id": 3,
            "task_id": "t-assist-1",
            "task_title": "Reward shaping",
            "attribution": ATTRIBUTION_ASSISTED,
            "accepted": True,
            "mode": "assist",
            "attempt": 1,
            "objective": "Reward hacking mitigation",
            "user_answer": "Use verifiable unit-test rewards instead of scalar proxy",
            "created_at": "2026-12-27T11:00:00+00:00",
        }
    ]
    ai_logs = [
        {
            "id": 4,
            "task_id": "t-ai-1",
            "task_title": "PPO Clipping",
            "attribution": ATTRIBUTION_AI,
            "accepted": False,
            "mode": "lead",
            "attempt": 2,
            "objective": "Clipping ratio bounds",
            "feedback": "Confused PPO critic loss with GRPO group baseline",
            "created_at": "2026-12-27T12:00:00+00:00",
        }
    ]

    m_solo = compute_concept_metrics(solo_logs)
    m_assisted = compute_concept_metrics(assisted_logs)
    m_ai = compute_concept_metrics(ai_logs)

    assert m_solo["elo"] > m_assisted["elo"] > DEFAULT_ELO > m_ai["elo"]
    assert m_solo["confidence"] > m_assisted["confidence"]
    assert "Subtract group mean and divide by std" in m_solo["what_user_knows"]
    assert "Confused PPO critic loss" in m_ai["what_user_mistakes"]
    assert m_solo["dominant_attribution"] == ATTRIBUTION_SOLO
    assert m_ai["dominant_attribution"] == ATTRIBUTION_AI

    graph = build_knowledge_graph_payload({"grpo": solo_logs, "ppo_policy_gradients": ai_logs})
    by_id = {n["id"]: n for n in graph["nodes"]}

    assert graph["max_depth"] == 3
    assert by_id["grpo"]["elo"] == m_solo["elo"]
    # Parent Level-1 subtopic and Level-0 domain roll up counts and Elo
    rl = by_id["reinforcement_learning"]
    ml = by_id["machine_learning"]
    assert rl["solo_count"] == 2
    assert rl["ai_count"] == 1
    assert ml["solo_count"] == 2
    assert ml["ai_count"] == 1
    assert ml["confidence"] > 0.0
    assert "GRPO" in rl["what_user_knows"]
    assert "Reinforcement Learning" in ml["what_user_knows"]


@pytest.mark.asyncio
async def test_teaching_engine_second_try_wrong_auto_resolves_to_ai():
    async def _fake_gen(schema, instructions, payload):
        return {
            "explanation": "Try thinking about normalizing within the sampled group.",
            "example": "Subtract the mean of [1, 3, 5].",
            "context": "GRPO removes the value critic.",
            "question": "How does GRPO compute advantages?",
            "options": _sample_lesson()["plan"]["decisions"][0]["options"],
            "rubric": ["Uses group mean baseline"],
        }

    async def _fake_assess(**kwargs):
        return {"kind": "valid_answer", "criteria": []}

    # 1st wrong answer in You Lead keeps decision open with pending_retry=True
    lesson = _sample_lesson(mode="lead")
    updated1, status1, ev1 = await apply_lesson_action(
        lesson,
        task_text="Implement GRPO",
        text="B",
        action="answer",
        option_id="B",
        question_id=None,
        revision=None,
        event_id="evt-1",
        generate_json=_fake_gen,
        assess_response=_fake_assess,
        skills_context={},
        known_skill_ids={"grpo"},
    )
    assert status1 == "advanced"
    assert ev1["accepted"] is False
    assert ev1["pending_retry"] is True
    assert "d1" not in updated1["resolved"]

    # 2nd wrong answer auto-resolves with AI default_resolution and attribution == 'ai'
    updated2, status2, ev2 = await apply_lesson_action(
        updated1,
        task_text="Implement GRPO",
        text="C",
        action="answer",
        option_id="C",
        question_id=None,
        revision=None,
        event_id="evt-2",
        generate_json=_fake_gen,
        assess_response=_fake_assess,
        skills_context={},
        known_skill_ids={"grpo"},
    )
    assert status2 == "released"
    assert ev2["accepted"] is False
    assert ev2["attribution"] == ATTRIBUTION_AI
    assert ev2["pending_retry"] is False
    assert updated2["resolved"]["d1"]["source"] == "ai"
    assert updated2["status"] == "released"


@pytest.mark.asyncio
async def test_teaching_engine_lead_second_try_correct_is_assisted_and_first_try_is_solo():
    async def _fake_gen(schema, instructions, payload):
        return {
            "explanation": "Subtract the group mean and divide by the standard deviation.",
            "example": "Rewards [1, 3, 5] become [-2, 0, 2] before scaling.",
            "context": "GRPO removes the value critic.",
            "question": "How does GRPO compute advantages?",
            "options": _sample_lesson()["plan"]["decisions"][0]["options"],
            "rubric": ["Uses group mean baseline"],
        }

    async def _fake_assess(**kwargs):
        return {"kind": "valid_answer", "criteria": []}

    common = dict(
        task_text="Implement GRPO",
        generate_json=_fake_gen,
        assess_response=_fake_assess,
        skills_context={},
        known_skill_ids={"grpo"},
        question_id=None,
        revision=None,
    )

    # 1st try correct in You Lead with NO upfront explanation (known skill) -> solo
    _, status_solo, ev_solo = await apply_lesson_action(
        _sample_lesson(mode="lead", known_skill=True),
        text="A",
        action="answer",
        option_id="A",
        event_id="evt-solo",
        **common,
    )
    assert status_solo == "released"
    assert ev_solo["accepted"] is True
    assert ev_solo["attribution"] == ATTRIBUTION_SOLO

    # 1st try correct in You Lead AFTER upfront explanation is displayed (unfamiliar skill) -> exposure (0 Elo gain, NOT solo, NOT assisted)
    _, status_exp_shown, ev_exp_shown = await apply_lesson_action(
        _sample_lesson(mode="lead", known_skill=False),
        text="A",
        action="answer",
        option_id="A",
        event_id="evt-exp-shown",
        **common,
    )
    assert status_exp_shown == "released"
    assert ev_exp_shown["accepted"] is True
    assert ev_exp_shown["assistance_level"] == ASSISTANCE_EXPLANATION
    assert ev_exp_shown["attribution"] == ATTRIBUTION_EXPOSURE
    assert ev_exp_shown["skip_legacy_evidence"] is True

    # 1st try wrong -> 2nd try correct in You Lead (hint only, no upfront explanation) -> assisted
    lesson_after_miss, _, _ = await apply_lesson_action(
        _sample_lesson(mode="lead", known_skill=True),
        text="B",
        action="answer",
        option_id="B",
        event_id="evt-miss",
        **common,
    )
    _, _, ev_hit = await apply_lesson_action(
        lesson_after_miss,
        text="A",
        action="answer",
        option_id="A",
        event_id="evt-hit",
        **common,
    )
    assert ev_hit["accepted"] is True
    assert ev_hit["attribution"] == ATTRIBUTION_ASSISTED

    # 1st try correct in Assist mode (no upfront explanation) -> assisted
    _, _, ev_assist = await apply_lesson_action(
        _sample_lesson(mode="assist", known_skill=True),
        text="A",
        action="answer",
        option_id="A",
        event_id="evt-assist",
        **common,
    )
    assert ev_assist["accepted"] is True
    assert ev_assist["attribution"] == ATTRIBUTION_ASSISTED

    # AI explained (uncertainty) -> logged immediately as ai; subsequent correct answer is exposure (requires fresh question)
    lesson_after_unc, _, ev_unc = await apply_lesson_action(
        _sample_lesson(mode="lead", known_skill=True),
        text="I don't know",
        action="uncertainty",
        option_id=None,
        event_id="evt-unc",
        **common,
    )
    assert lesson_after_unc["ai_explained"]["d1"] is True
    assert ev_unc is not None
    assert ev_unc["attribution"] == ATTRIBUTION_AI
    assert ev_unc["assistance_level"] == ASSISTANCE_EXPLANATION
    assert ev_unc["accepted"] is False
    _, _, ev_after = await apply_lesson_action(
        lesson_after_unc,
        text="A",
        action="answer",
        option_id="A",
        event_id="evt-after",
        **common,
    )
    assert ev_after["accepted"] is True
    assert ev_after["attribution"] == ATTRIBUTION_EXPOSURE
    assert ev_after["assistance_level"] == ASSISTANCE_EXPLANATION


def test_knowledge_graph_http_endpoints_and_profile_seeding(tmp_path):
    client = TestClient(_make_app(tmp_path))

    # Empty graph still returns all 14 curated domains at depth 3
    empty = client.get("/skills/graph")
    assert empty.status_code == 200
    g0 = empty.json()
    assert g0["max_depth"] == 3
    assert len(g0["domains"]) == 14
    assert g0["summary"]["total_interactions"] == 0

    # Loading rusty_expert seeds rich multi-domain concept logs (including GRPO, caching, SQL, security)
    prof = client.post("/profile", json={"id": "rusty_expert"})
    assert prof.status_code == 200

    g1 = client.get("/skills/graph").json()
    assert g1["summary"]["active_concepts"] >= 4
    assert g1["summary"]["solo_count"] > 0

    # Concept detail endpoint returns full breadcrumb + concept interaction log
    detail = client.get("/skills/graph/caching_ttl")
    assert detail.status_code == 200
    body = detail.json()
    d = body["concept"]
    assert d["id"] == "caching_ttl"
    assert [step["id"] for step in d["path"]] == ["databases", "indexing_storage", "caching_ttl"]
    assert d["solo_count"] >= 2
    assert d["elo"] > DEFAULT_ELO
    assert len(body["logs"]) >= 2

    # Curated GRPO path exists and is also seeded cleanly under beginner
    grpo = client.get("/skills/graph/grpo").json()["concept"]
    assert [step["id"] for step in grpo["path"]] == ["machine_learning", "reinforcement_learning", "grpo"]
    assert grpo["dominant_attribution"] == "untested"

    # Unknown concept returns 404
    assert client.get("/skills/graph/not_a_real_concept_xyz").status_code == 404


def test_flow_persists_concept_logs_and_updates_graph_in_sqlite(tmp_path):
    store = Store(str(tmp_path / "flow_kg.db"))
    cfg = Settings(kalo_db=str(tmp_path / "flow_kg.db"), runner="demo", kalo_mock=True)
    flow = FlowService(store, cfg)

    store.add_concept_log(
        user_id="u1",
        concept_id="grpo",
        task_id="task-1",
        task_title="Train reasoning policy with GRPO",
        mode="lead",
        attempt=1,
        accepted=True,
        attribution=ATTRIBUTION_SOLO,
        question="How does GRPO compute advantages?",
        user_answer="Normalize rewards relative to group mean and std",
        objective="Group-relative reward normalization",
        feedback="Accurate group baseline explanation.",
    )
    graph = flow.get_skill_graph("u1")
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes["grpo"]["solo_count"] == 1
    assert nodes["grpo"]["elo"] > DEFAULT_ELO
    assert nodes["reinforcement_learning"]["solo_count"] == 1
    assert nodes["machine_learning"]["solo_count"] == 1

    # Other users stay isolated
    other_graph = flow.get_skill_graph("u2")
    assert other_graph["summary"]["total_interactions"] == 0
