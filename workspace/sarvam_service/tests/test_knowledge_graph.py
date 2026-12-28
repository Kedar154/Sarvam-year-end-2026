"""Tests for the 3-level Skill Knowledge Graph in workspace/sarvam_service."""
from __future__ import annotations

import json
from uuid import uuid4

import httpx

from knowledge_graph import (
    ASSISTANCE_EXPLANATION,
    ASSISTANCE_NONE,
    ATTRIBUTION_AI,
    ATTRIBUTION_ASSISTED,
    ATTRIBUTION_EXPOSURE,
    ATTRIBUTION_SOLO,
    DEFAULT_ELO,
    build_knowledge_graph_payload,
    classify_attribution,
    compute_concept_metrics,
    get_concept_path,
)
from test_lead_pipeline import PATH, TASK, Provider, TaskBackend, answer, ask, state, task_payload
from test_service import make_test_client


def test_sarvam_service_knowledge_graph_exposure_then_fresh_question_solo(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        # Initial empty graph has all 14 domains and max_depth == 3
        empty = client.get("/api/sarvam/skills/graph/learner-one")
        assert empty.status_code == 200
        g0 = empty.json()
        assert g0["max_depth"] == 3
        assert len(g0["domains"]) == 14
        assert g0["summary"]["total_interactions"] == 0

        # Task 1: brand-new concepts -> upfront explanation shown -> first-try correct is LEARNING EXPOSURE ONLY (0 Elo gain!)
        payload = task_payload()
        payload.update(title="CSV importer v1", description=TASK)
        client.post("/api/tasks", json=payload)
        for _ in range(3):
            flow = state(tmp_path)
            ask(backend, flow)
            resp, _ = answer(client, flow)
            assert resp.status_code == 201

        graph = client.get("/api/sarvam/learning/graph").json()
        assert graph["summary"]["solo_count"] == 0
        assert graph["summary"]["assisted_count"] == 0
        assert graph["summary"]["exposure_count"] == 3
        assert graph["summary"]["distinct_tasks"] == 1
        assert graph["summary"]["average_elo"] == DEFAULT_ELO

        # Concept detail confirms learning exposure, zero Elo gain, and needs_fresh_question=True
        detail = client.get("/api/sarvam/skills/graph/learner-one/validation").json()
        node = detail["concept"]
        assert node["id"] == "validation"
        assert len(node["path"]) == 3
        assert node["exposure_count"] == 1
        assert node["solo_count"] == 0
        assert node["assisted_count"] == 0
        assert node["elo"] == DEFAULT_ELO
        assert node["needs_fresh_question"] is True
        assert node["distinct_tasks"] == 1
        assert node["confidence"] <= 0.28
        assert detail["logs"][0]["assistance_level"] == ASSISTANCE_EXPLANATION
        assert detail["logs"][0]["accepted"] is True
        assert "[E1]" in node["what_user_knows"]

        # Parent node distinct_tasks MUST be 1 (NOT 2 or 3!) even though 1 task touched 3 sibling concepts
        by_id = {n["id"]: n for n in graph["nodes"]}
        parent_sub = by_id[node["parent_id"]]
        parent_dom = by_id[node["domain_id"]]
        assert parent_sub["distinct_tasks"] == 1
        assert parent_dom["distinct_tasks"] == 1

        # Task 2 (fresh task on those exposed concepts): upfront explanation is now hidden -> 1st-try correct earns SOLO!
        payload2 = task_payload()
        payload2.update(title="CSV importer v2", description=TASK)
        client.post("/api/tasks", json=payload2)
        for _ in range(3):
            flow2 = state(tmp_path)
            ask(backend, flow2)
            resp2, _ = answer(client, flow2)
            assert resp2.status_code == 201

        graph2 = client.get("/api/sarvam/learning/graph").json()
        assert graph2["summary"]["solo_count"] == 3
        assert graph2["summary"]["distinct_tasks"] == 2
        assert graph2["summary"]["average_elo"] > DEFAULT_ELO
        detail2 = client.get("/api/sarvam/skills/graph/learner-one/validation").json()
        assert detail2["concept"]["solo_count"] == 1
        assert detail2["concept"]["elo"] > DEFAULT_ELO
        assert detail2["concept"]["needs_fresh_question"] is False

        # Curated GRPO path exists even before practice
        grpo = client.get("/api/sarvam/skills/graph/learner-one/grpo").json()["concept"]
        assert [p["id"] for p in grpo["path"]] == [
            "machine_learning",
            "reinforcement_learning",
            "grpo",
        ]
        assert grpo["dominant_attribution"] == "untested"


def test_sarvam_service_clarification_turn_logs_concept_event_immediately(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        payload = task_payload()
        payload.update(title="CSV importer", description=TASK)
        client.post("/api/tasks", json=payload)

        flow = state(tmp_path)
        ask(backend, flow)
        resp, _ = answer(client, flow, "Can you explain how row validation should work?", action="clarification")
        assert resp.status_code == 201

        # Explanation-only turn MUST appear immediately in concept_logs before any answer is given
        detail = client.get("/api/sarvam/skills/graph/learner-one/validation").json()
        assert len(detail["logs"]) == 1
        assert detail["logs"][0]["attribution"] == ATTRIBUTION_AI
        assert detail["logs"][0]["assistance_level"] == ASSISTANCE_EXPLANATION
        assert detail["logs"][0]["accepted"] is False
        assert detail["concept"]["ai_count"] == 1
        assert "Requested explanation" in detail["concept"]["what_user_mistakes"]


def test_sarvam_service_second_wrong_try_resolves_to_ai_in_graph(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        payload = task_payload()
        payload.update(title="CSV importer", description=TASK)
        client.post("/api/tasks", json=payload)

        # 1st wrong answer keeps decide_validation open
        flow = state(tmp_path)
        ask(backend, flow)
        r1, _ = answer(client, flow, "B", option_id="B")
        assert r1.status_code == 201
        assert "decide_validation" not in state(tmp_path)["lead"]["resolved"]

        # 2nd wrong answer auto-resolves decide_validation with AI default resolution and logs attribution == 'ai'
        flow2 = state(tmp_path)
        ask(backend, flow2)
        r2, _ = answer(client, flow2, "C", option_id="C")
        assert r2.status_code == 201
        assert state(tmp_path)["lead"]["resolved"]["decide_validation"]["source"] == "ai"

        graph = client.get("/api/sarvam/skills/graph/learner-one").json()
        assert graph["summary"]["ai_count"] == 1
        assert graph["summary"]["solo_count"] == 0
        by_id = {n["id"]: n for n in graph["nodes"]}
        assert by_id["validation"]["ai_count"] == 1
        assert by_id["validation"]["elo"] < DEFAULT_ELO
        assert "Open gaps:" in by_id["validation"]["what_user_mistakes"]


def test_sarvam_service_duplicate_100x_and_parent_task_union():
    repeated = [
        {
            "id": i,
            "task_id": "dup-task",
            "decision_id": "d1",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "assistance_level": ASSISTANCE_NONE,
            "attribution": ATTRIBUTION_SOLO,
            "user_answer": "Validate before writing and return structured row errors",
            "created_at": "2026-12-27T10:00:00+00:00",
        }
        for i in range(100)
    ]
    m = compute_concept_metrics(repeated)
    assert m["solo_count"] == 1
    assert m["duplicates_ignored"] == 99
    assert m["distinct_tasks"] == 1
    assert m["confidence"] <= 0.42

    graph = build_knowledge_graph_payload({"grpo": repeated[:1], "ppo_policy_gradients": [{**repeated[0], "decision_id": "d2"}]})
    by_id = {n["id"]: n for n in graph["nodes"]}
    assert by_id["reinforcement_learning"]["distinct_tasks"] == 1
    assert by_id["machine_learning"]["distinct_tasks"] == 1
    assert graph["summary"]["distinct_tasks"] == 1


def test_sarvam_service_attribution_matrix():
    assert classify_attribution(mode="lead", accepted=True, attempt=1, explanation_shown=False) == ATTRIBUTION_SOLO
    assert classify_attribution(mode="lead", accepted=True, attempt=1, explanation_shown=True) == ATTRIBUTION_EXPOSURE
    assert classify_attribution(mode="lead", accepted=True, attempt=2, explanation_shown=False) == ATTRIBUTION_ASSISTED
    assert classify_attribution(mode="assist", accepted=True, attempt=1, explanation_shown=False) == ATTRIBUTION_ASSISTED
    assert classify_attribution(mode="lead", accepted=False, attempt=2) == ATTRIBUTION_AI
    assert classify_attribution(mode="assist", accepted=False, attempt=2) == ATTRIBUTION_AI
    assert classify_attribution(mode="lead", accepted=True, attempt=1, ai_explained=True) == ATTRIBUTION_EXPOSURE
    assert [p["id"] for p in get_concept_path("grpo")] == [
        "machine_learning",
        "reinforcement_learning",
        "grpo",
    ]
