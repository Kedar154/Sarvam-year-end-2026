"""Tests for the 3-level Skill Knowledge Graph in workspace/sarvam_service."""
from __future__ import annotations

import json
from uuid import uuid4

import httpx

from knowledge_graph import (
    ATTRIBUTION_AI,
    ATTRIBUTION_ASSISTED,
    ATTRIBUTION_SOLO,
    DEFAULT_ELO,
    classify_attribution,
    get_concept_path,
)
from test_lead_pipeline import PATH, TASK, Provider, TaskBackend, answer, ask, state, task_payload
from test_service import make_test_client


def test_sarvam_service_knowledge_graph_endpoints_and_solo_attribution(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        # Initial empty graph has all 14 domains and max_depth == 3
        empty = client.get("/api/sarvam/skills/graph/learner-one")
        assert empty.status_code == 200
        g0 = empty.json()
        assert g0["max_depth"] == 3
        assert len(g0["domains"]) == 14
        assert g0["summary"]["total_interactions"] == 0

        # Run a structured You Lead task and answer all 3 decisions correctly on 1st try
        payload = task_payload()
        payload.update(title="CSV importer", description=TASK)
        client.post("/api/tasks", json=payload)
        for _ in range(3):
            flow = state(tmp_path)
            ask(backend, flow)
            resp, _ = answer(client, flow)
            assert resp.status_code == 201

        # Authenticated /api/sarvam/learning/graph reflects all 3 interactions.
        # Because this is the learner's first task on unfamiliar concepts, an upfront explanation
        # was displayed before each question, so first-try correct answers count as 'assisted' (NEVER 'solo').
        graph_resp = client.get("/api/sarvam/learning/graph")
        assert graph_resp.status_code == 200
        graph = graph_resp.json()
        assert graph["summary"]["solo_count"] == 0
        assert graph["summary"]["assisted_count"] == 3
        assert graph["summary"]["active_concepts"] >= 2
        assert graph["summary"]["average_elo"] > DEFAULT_ELO

        # Concept detail endpoint returns breadcrumb, Elo, confidence, and answer-derived summary
        detail = client.get("/api/sarvam/skills/graph/learner-one/validation")
        assert detail.status_code == 200
        body = detail.json()
        node = body["concept"]
        assert node["id"] == "validation"
        assert len(node["path"]) == 3
        assert node["assisted_count"] == 1
        assert node["solo_count"] == 0
        assert node["distinct_tasks"] == 1
        assert node["confidence"] <= 0.42
        assert "Validate the record" in node["what_user_knows"]
        assert node["elo"] > DEFAULT_ELO
        assert len(body["logs"]) >= 1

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
        assert "Observed mistakes" in by_id["validation"]["what_user_mistakes"] or "Needs work" in by_id["validation"]["what_user_mistakes"]


def test_sarvam_service_attribution_matrix():
    assert classify_attribution(mode="lead", accepted=True, attempt=1, explanation_shown=False) == ATTRIBUTION_SOLO
    assert classify_attribution(mode="lead", accepted=True, attempt=1, explanation_shown=True) == ATTRIBUTION_ASSISTED
    assert classify_attribution(mode="lead", accepted=True, attempt=2) == ATTRIBUTION_ASSISTED
    assert classify_attribution(mode="assist", accepted=True, attempt=1) == ATTRIBUTION_ASSISTED
    assert classify_attribution(mode="lead", accepted=False, attempt=2) == ATTRIBUTION_AI
    assert classify_attribution(mode="assist", accepted=False, attempt=2) == ATTRIBUTION_AI
    assert classify_attribution(mode="lead", accepted=True, attempt=1, ai_explained=True) == ATTRIBUTION_AI
    assert [p["id"] for p in get_concept_path("grpo")] == [
        "machine_learning",
        "reinforcement_learning",
        "grpo",
    ]
