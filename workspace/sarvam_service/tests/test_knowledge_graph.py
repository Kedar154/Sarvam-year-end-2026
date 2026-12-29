"""Tests for the 3-level Skill Knowledge Graph in workspace/sarvam_service."""
from __future__ import annotations

import json
from uuid import uuid4

import httpx

from knowledge_graph import (
    ASSISTANCE_EXPLANATION,
    ASSISTANCE_HINT,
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
from lead_pipeline import synthesize_concept_assessment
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

        # Learning history MUST agree 100% with the graph: learning_exposure (NOT assisted_success!)
        history1 = client.get("/api/sarvam/learning/history").json()
        assert all(c["outcome"] == "learning_exposure" for c in history1["contributions"])
        assert all(s["learning_exposures"] == 1 and s["assisted_successes"] == 0 for s in history1["skills"].values())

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

        # Learning history for Task 2 also reflects independent_success consistently
        history2 = client.get("/api/sarvam/learning/history").json()
        assert any(c["outcome"] == "independent_success" for c in history2["contributions"])
        assert all(s["independent_successes"] == 1 for s in history2["skills"].values())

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

    # Hint-assisted answer with 0 solo successes MUST NOT clear needs_fresh_question
    hint_only = [
        {
            "id": 1,
            "task_id": "t1",
            "decision_id": "d1",
            "mode": "lead",
            "attempt": 1,
            "accepted": True,
            "assistance_level": ASSISTANCE_EXPLANATION,
            "attribution": ATTRIBUTION_EXPOSURE,
            "user_answer": "Use group baseline",
            "created_at": "2026-12-27T10:00:00+00:00",
        },
        {
            "id": 2,
            "task_id": "t2",
            "decision_id": "d2",
            "mode": "lead",
            "attempt": 2,
            "accepted": True,
            "assistance_level": ASSISTANCE_HINT,
            "attribution": ATTRIBUTION_ASSISTED,
            "user_answer": "Normalize by group std after retry hint",
            "created_at": "2026-12-27T11:00:00+00:00",
        },
    ]
    m_hint = compute_concept_metrics(hint_only)
    assert m_hint["solo_count"] == 0
    assert m_hint["assisted_count"] == 1
    assert m_hint["needs_fresh_question"] is True


def test_sarvam_service_model_written_concept_synthesis_and_guardrails(tmp_path):
    import asyncio
    from lead_pipeline import _has_unsupported_independence_wording

    class SynthProvider:
        def __init__(self, payload):
            self.payload = payload

        async def teaching_json(self, contract, instructions, data):
            assert contract.__name__ == "ConceptSynthesis"
            return self.payload

    # Stage 1 direct-negation wording checks:
    # - Reported bypass ("no mistakes" must NOT excuse "Independently understands") -> REJECTED (True)
    assert _has_unsupported_independence_wording("Independently understands validation with no mistakes.") is True
    assert _has_unsupported_independence_wording("Unaided understanding demonstrated with no errors.") is True
    assert _has_unsupported_independence_wording("Solved on their own with zero mistakes.") is True
    # - Valid negative/requirement statements where negation directly applies to independence -> ACCEPTED (False)
    assert _has_unsupported_independence_wording("Independent understanding has not been demonstrated yet.") is False
    assert _has_unsupported_independence_wording("No independent mastery has been verified.") is False
    assert _has_unsupported_independence_wording("Requires a fresh unaided question before mastery credit.") is False

    exposure_log = {
        "id": 1,
        "task_id": "t1",
        "decision_id": "d1",
        "mode": "lead",
        "attempt": 1,
        "accepted": True,
        "assistance_level": ASSISTANCE_EXPLANATION,
        "attribution": ATTRIBUTION_EXPOSURE,
        "objective": "Validate rows before durable writes",
        "user_answer": "Validate each CSV row before committing and report invalid rows",
        "created_at": "2026-12-27T10:00:00+00:00",
    }
    exposure_metrics = compute_concept_metrics([exposure_log])

    # Guardrail 1: rejects nonexistent citation E999 even alongside valid E1
    hallucinated_ref = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {"observation": "Applied validation after explanation.", "category": "exposure", "evidence_ids": ["E1", "E999"]},
                ]
            }),
            concept_name="Validation",
            metrics=exposure_metrics,
        )
    )
    assert hallucinated_ref is None

    # Guardrail 2: rejects an 'independent' claim citing real but insufficient evidence (E1 is exposure, NOT solo!)
    wrong_category = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {"observation": "Validated CSV rows before writes.", "category": "independent", "evidence_ids": ["E1"]},
                ]
            }),
            concept_name="Validation",
            metrics=exposure_metrics,
        )
    )
    assert wrong_category is None

    # Guardrail 3: rejects reported wording bypass ("Independently understands with no mistakes") even inside 'exposure' category
    bypass_wording = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {"observation": "Independently understands pre-write validation with no mistakes.", "category": "exposure", "evidence_ids": ["E1"]},
                ]
            }),
            concept_name="Validation",
            metrics=exposure_metrics,
        )
    )
    assert bypass_wording is None

    # Guardrail 4: rejects ignoring active mistakes (active_gaps non-empty without a citing mistake claim)
    gap_metrics = compute_concept_metrics([
        {
            "id": 1,
            "task_id": "t1",
            "decision_id": "d1",
            "mode": "lead",
            "attempt": 2,
            "accepted": False,
            "assistance_level": "ai_resolved",
            "attribution": ATTRIBUTION_AI,
            "objective": "Validate rows before durable writes",
            "user_answer": "Write first and clean up later",
            "feedback": "Writing unvalidated rows can corrupt stored state",
            "created_at": "2026-12-27T10:00:00+00:00",
        }
    ])
    ignored_gaps = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {"observation": "No mistakes recorded on validation.", "category": "mistake", "evidence_ids": ["E1"]},
                ]
            }),
            concept_name="Validation",
            metrics=gap_metrics,
        )
    )
    assert ignored_gaps is None

    # Guardrail 5: accepts valid structured exposure claim with direct negative statement, renders grounded prose
    valid = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {
                        "observation": "Applied pre-write validation after seeing the explanation; independent understanding has not been demonstrated yet.",
                        "category": "exposure",
                        "evidence_ids": ["E1"],
                    },
                ]
            }),
            concept_name="Validation",
            metrics=exposure_metrics,
        )
    )
    assert valid is not None
    assert valid["source"] == "sarvam_105b"
    assert "[E1]" in valid["what_user_knows"]
    assert "fresh unaided question" in valid["what_user_knows"].lower()
    assert len(valid["claims"]) == 1

    # Guardrail 6: accepts valid 'independent' claim ONLY when backed by an actual solo ref
    solo_log = {
        "id": 2,
        "task_id": "t2",
        "decision_id": "d1",
        "mode": "lead",
        "attempt": 1,
        "accepted": True,
        "assistance_level": ASSISTANCE_NONE,
        "attribution": ATTRIBUTION_SOLO,
        "objective": "Validate rows before durable writes",
        "user_answer": "Validate schema before committing transactions",
        "created_at": "2026-12-28T10:00:00+00:00",
    }
    solo_metrics = compute_concept_metrics([exposure_log, solo_log])
    # Citing E1 (exposure) as independent MUST fail even though E2 (solo) exists!
    bad_solo_ref = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {"observation": "Independently validated schemas before writes.", "category": "independent", "evidence_ids": ["E1"]},
                ]
            }),
            concept_name="Validation",
            metrics=solo_metrics,
        )
    )
    assert bad_solo_ref is None

    # Citing E2 (actual solo ref) as independent SUCCEEDS!
    good_solo = asyncio.run(
        synthesize_concept_assessment(
            SynthProvider({
                "claims": [
                    {"observation": "Independently validated schemas before committing transactions.", "category": "independent", "evidence_ids": ["E2"]},
                ]
            }),
            concept_name="Validation",
            metrics=solo_metrics,
        )
    )
    assert good_solo is not None
    assert "[E2]" in good_solo["what_user_knows"]

    # Stale cached summary from an older validator_version MUST be ignored even when log_count matches!
    stale_graph = build_knowledge_graph_payload(
        {"validation": [exposure_log]},
        synthesized_summaries={
            "validation": {
                "what_user_knows": "Old unvalidated summary claiming independent mastery [E999].",
                "what_user_mistakes": "No mistakes.",
                "source": "sarvam_105b",
                "log_count": 1,
                "validator_version": "v1",
            }
        },
    )
    stale_node = next(n for n in stale_graph["nodes"] if n["id"] == "validation")
    assert stale_node["assessment"]["source"] == "deterministic"
    assert "[E999]" not in stale_node["what_user_knows"]

    # Current validator_version summary IS accepted cleanly and persisted via TeachingFlowStore
    from teaching_flow import TeachingFlowStore

    store = TeachingFlowStore(tmp_path / "cache_version.sqlite3")
    with store.connect() as db:
        db.execute(
            "INSERT INTO concept_logs (event_key, user_id, concept_id, task_id, task_title, decision_id, mode, attempt, accepted, assistance_level, attribution, pending_retry, question, user_answer, objective, feedback, created_at) "
            "VALUES ('ev1', 'u1', 'validation', 't1', 'CSV', 'd1', 'lead', 1, 1, 'explanation', 'exposure', 0, 'Q?', 'Validate rows', 'Obj', '', '2026-12-27T10:00:00+00:00')"
        )
    store.save_concept_summary(
        "u1",
        "validation",
        log_count=1,
        what_user_knows="Stale v1 summary [E999].",
        what_user_mistakes="None.",
        validator_version="v1",
    )
    assert store.concept_detail("u1", "validation")["concept"]["assessment"]["source"] == "deterministic"

    store.save_concept_summary(
        "u1",
        "validation",
        log_count=1,
        what_user_knows=valid["what_user_knows"],
        what_user_mistakes=valid["what_user_mistakes"],
        source=valid["source"],
        validator_version=valid["validator_version"],
    )
    fresh_node = store.concept_detail("u1", "validation")["concept"]
    assert fresh_node["assessment"]["source"] == "sarvam_105b"
    assert fresh_node["assessment"]["validator_version"] == valid["validator_version"]
    assert "[E1]" in fresh_node["what_user_knows"]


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
def test_parent_history_includes_older_descendant_tasks_and_keeps_owners_separate(tmp_path):
    from teaching_flow import TeachingFlowStore
    store = TeachingFlowStore(tmp_path / "history.sqlite")
    with store.connect() as db:
        for index in range(25):
            db.execute("INSERT INTO concept_logs (user_id, concept_id, task_id, attribution, created_at) VALUES (?, ?, ?, ?, ?)", ("owner", "grpo", f"task-{index}", "solo", f"2026-12-{index + 1:02d}T10:00:00Z"))
        db.execute("INSERT INTO concept_logs (user_id, concept_id, task_id, attribution, created_at) VALUES (?, ?, ?, ?, ?)", ("other", "grpo", "private-task", "solo", "2026-12-31T10:00:00Z"))
    for concept in ("grpo", "reinforcement_learning", "machine_learning"):
        first = store.concept_history("owner", concept, 8, 0)
        last = store.concept_history("owner", concept, 8, 24)
        assert first["total"] == 25
        assert len(first["entries"]) == 8
        assert first["entries"][0]["task_id"] == "task-24"
        assert [entry["task_id"] for entry in last["entries"]] == ["task-0"]
    assert store.concept_history("owner", "missing") == {"entries": [], "total": 0}
