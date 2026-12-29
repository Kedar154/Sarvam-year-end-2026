from __future__ import annotations

import json
from uuid import uuid4

import httpx

from test_service import make_test_client
from teaching_flow import TeachingFlowStore, needs_scaffolding, question_focus


PATH = "/api/world/agents/priya/messages"
TASK = "Build a Python TTL cache with expiration tests. Deadline: 48 hours from now. Personal project with low impact. Use a new scratch folder. Do not commit or push."


class Backend:
    def __init__(self):
        self.rows = []
        self.posts = []
        self.fail_post = False
        self.authorized = True
        self.owner = "learner-one"
        self.tasks = {}
        self.assignments = []
        self.fail_assignment = False

    def __call__(self, request):
        assert request.headers["accept-encoding"] == "identity"
        if not self.authorized:
            return httpx.Response(401, json={"error": "unauthorized"})
        if request.url.path == "/api/world/me":
            return httpx.Response(200, json={"id": self.owner})
        if request.url.path == "/api/tasks":
            if request.method == "GET":
                return httpx.Response(200, json=list(self.tasks.values()))
            task = {"id": str(uuid4()), "status": "todo", **json.loads(request.content)}
            self.tasks[task["id"]] = task
            if task.get("assigned_agent_id"):
                self.assignments.append(task["id"])
            return httpx.Response(201, json=task)
        if request.url.path.startswith("/api/tasks/") and request.method == "PATCH":
            task_id = request.url.path.rsplit("/", 1)[1]
            patch = json.loads(request.content)
            if patch.get("assigned_agent_id"):
                if self.fail_assignment:
                    return httpx.Response(503, json={"error": "unavailable"})
                if self.tasks[task_id].get("assigned_agent_id") != patch["assigned_agent_id"]:
                    self.assignments.append(task_id)
            self.tasks[task_id].update(patch)
            return httpx.Response(200, json={"ok": True})
        if request.method == "GET":
            return httpx.Response(200, json=self.rows)
        if self.fail_post:
            return httpx.Response(503, json={"error": "unavailable"})
        payload = json.loads(request.content)
        self.posts.append(payload)
        message = {"id": str(uuid4()), "created_at": f"2026-12-27T12:00:{len(self.rows):02d}Z", "author_kind": "user", "author_user_id": self.owner, "body": payload["body"]}
        self.rows.append(message)
        return httpx.Response(201, json=message)

    def question(self, text="How would you store the value and determine expiration?"):
        self.rows.append({"id": str(len(self.rows)), "created_at": f"2026-12-27T12:00:{len(self.rows):02d}Z", "author_kind": "agent", "body": text})


def send(client, body, **kwargs):
    return client.post(PATH, json={"body": body}, **kwargs)


def test_question_feedback_wait_release_and_personal_evidence(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        first = send(client, TASK)
        assert first.status_code == 201
        assert "[LOKA TEACHING TURN: design_question]" in first.json()["body"]
        assert "Wait for the person's answer" in first.json()["body"]
        assert send(client, "Store values with timestamps").status_code == 409
        assert len(backend.posts) == 1
        backend.question()
        answer = "I would store a value and its expiry timestamp, checking it on each read."
        feedback = send(client, answer)
        assert feedback.headers["x-sarvam-teaching-stage"] == "feedback_question"
        assert "First give concise, specific feedback" in feedback.json()["body"]
        assert "without making the tests sleep" in feedback.json()["body"]
        assert send(client, answer).json() == feedback.json()
        assert len(backend.posts) == 2
        assert send(client, "Use an injected clock to simulate time passing").status_code == 409
        backend.question("How can we test expiry without sleeping?")
        final = send(client, "Use an injected fake monotonic clock and advance it in the tests.")
        assert final.headers["x-sarvam-teaching-stage"] == "released"
        assert "Give specific feedback on the follow-up" in final.json()["body"]
        assert "Do not commit or push" in final.json()["body"]
        assert "intake service will create and assign" in final.json()["body"]
        assert len(backend.tasks) == len(backend.assignments) == 1
        profile = client.get("/api/sarvam/skills/learner-one").json()
        assert len(profile["topics"]["caching"]["history"]) == 2
        assert profile["topics"]["caching"]["history"][0]["evidence_excerpt"] == answer
        assert client.get("/api/sarvam/skills/default_dev").json()["topics"] == {}
        thanks = send(client, "Thanks, that makes sense")
        assert thanks.json()["body"] == "Thanks, that makes sense"


def test_wait_survives_restart_and_short_answer_does_not_release(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, TASK)
    backend.question()
    with make_test_client(tmp_path, rust_handler=backend) as restarted:
        brief = send(restarted, "yes")
        assert "clarify_answer" in brief.json()["body"]
        state = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get(f"learner-one:{PATH}")
        assert state["stage"] == "design_question"
        assert state["answers"] == []
        backend.question("Can you explain why?")
        assert send(restarted, "I would compare expiry against a monotonic clock").headers["x-sarvam-teaching-stage"] == "feedback_question"


def test_unsure_answer_gets_example_without_advancing_or_scoring(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, TASK)
        backend.question()
        for answer in ["i dont know tbh", "I don't understand caching", "I have no idea"]:
            response = send(client, answer)
            assert response.headers["x-sarvam-teaching-stage"] == "design_question"
            assert "clarify_answer" in response.json()["body"]
            assert "fake time to 16" in response.json()["body"]
            backend.question("What should get return at fake time 16, and why?")
        assert client.get("/api/sarvam/skills/learner-one").json()["topics"]["caching"]["history"] == []
        assert send(client, "None because the expiry was 15 and the clock is now 16").headers["x-sarvam-teaching-stage"] == "feedback_question"


def test_failed_delivery_does_not_advance_or_assess(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        backend.fail_post = True
        assert send(client, TASK).status_code == 503
        flows = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3")
        assert flows.get(f"learner-one:{PATH}") is None
        backend.fail_post = False
        send(client, TASK)
        backend.question()
        backend.fail_post = True
        assert send(client, "Use a monotonic timestamp for expiry").status_code == 503
        assert flows.get(f"learner-one:{PATH}")["stage"] == "design_question"
        assert client.get("/api/sarvam/skills/learner-one").json()["topics"]["caching"]["history"] == []


def test_urgent_deadline_in_plain_task_bypasses_teaching(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = send(client, "Build a TTL cache. Deadline: 30 minutes from now. Low impact.")
        assert response.headers["x-sarvam-teaching-mode"] == "direct_helping"
        assert "TEACHING TURN" not in response.json()["body"]
        flow = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get(f"learner-one:{PATH}")
        assert flow["assignment_done"]
        assert backend.assignments == [flow["task_id"]]


def test_explicit_skip_and_operational_answers_preserve_control(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, TASK)
        permission = client.post(PATH, json={"body": "Approve plan", "answers": "permission-card"})
        assert permission.json()["body"] == "Approve plan"
        skip = send(client, "skip teaching")
        assert skip.headers["x-sarvam-teaching-stage"] == "released"
        assert TASK in skip.json()["body"]
        assert client.get("/api/sarvam/skills/learner-one").json()["topics"]["caching"]["history"] == []


def test_auth_and_other_learners_do_not_consume_pending_answer(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, TASK)
        backend.question()
        backend.authorized = False
        assert send(client, "I would compare expiry against the clock").status_code == 401
        assert len(backend.posts) == 1
        backend.authorized = True
        backend.owner = "another-learner"
        answer = "I would compare expiry against the clock"
        assert send(client, answer).json()["body"] == answer
        assert TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get(f"learner-one:{PATH}")["stage"] == "design_question"


def test_automated_test_answers_do_not_change_personal_skill_scores(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, TASK, headers={"x-loka-test-run": "true"})
        backend.question()
        send(client, "Use values and monotonic expiry timestamps")
        backend.question("How do we avoid sleeping in tests?")
        send(client, "Inject a fake clock and advance its value")
        profile = client.get("/api/sarvam/skills/learner-one").json()
        assert profile["topics"]["caching"]["history"] == []


def test_answering_a_teaching_card_still_uses_the_teaching_flow(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, TASK)
        backend.question()
        response = client.post(PATH, json={"body": "Store values and expiry timestamps", "answers": backend.rows[-1]["id"]})
        assert response.headers["x-sarvam-teaching-stage"] == "feedback_question"
        assert "answers" not in backend.posts[-1]


def test_clarification_questions_are_not_mistaken_for_design_answers():
    assert needs_scaffolding("What is a monotonic clock?")
    assert needs_scaffolding("Please explain what expiration means")
    assert not needs_scaffolding("Use an expiry timestamp and compare it on reads")


def test_cache_without_expiry_uses_general_design_questions():
    assert "expired" not in question_focus("Build an LRU cache with a maximum capacity")[0]


def test_classroom_answers_continue_the_original_teaching_flow(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        root = send(client, TASK).json()
        backend.question()
        response = send(client, "Store each value with an expiry timestamp", headers={"x-loka-classroom": root["id"]})
        assert response.headers["x-sarvam-teaching-stage"] == "feedback_question"
        assert f"[LOKA CLASSROOM: {root['id']}]" in response.json()["body"]
        state = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get(f"learner-one:{PATH}")
        assert state["root_message_id"] == root["id"]


def test_archived_classroom_discussion_does_not_advance_a_different_lesson(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        old_root = send(client, TASK).json()
        send(client, "skip teaching")
        new_root = send(client, "Build a linear regression model. Deadline: 48 hours. Personal project, low impact.").json()
        response = send(client, "Can you explain the expiry boundary?", headers={"x-loka-classroom": old_root["id"]})
        assert response.headers["x-sarvam-classroom"] == old_root["id"]
        assert "classroom_question" in response.json()["body"]
        state = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get(f"learner-one:{PATH}")
        assert state["root_message_id"] == new_root["id"]
        assert state["stage"] == "design_question"
        assert state["answers"] == []


def test_classroom_requires_a_real_owned_teaching_root(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, "Explain this", headers={"x-loka-classroom": "invalid"}).status_code == 400
        assert send(client, "Explain this", headers={"x-loka-classroom": str(uuid4())}).status_code == 404
        root = send(client, TASK).json()
        backend.owner = "another-learner"
        assert send(client, "Explain this", headers={"x-loka-classroom": root["id"]}).status_code == 404


def test_classroom_can_reopen_after_learning_finishes(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        root = send(client, TASK).json()
        send(client, "skip teaching", headers={"x-loka-classroom": root["id"]})
        response = send(client, "What does monotonic mean?", headers={"x-loka-classroom": root["id"]})
        assert "classroom_question" in response.json()["body"]
        assert "Do not create tasks" in response.json()["body"]
        assert client.get("/api/sarvam/skills/learner-one").json()["topics"]["caching"]["history"] == []


def test_chat_task_missing_both_asks_then_collects_and_opens_classroom(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        first = send(client, "Build a Python TTL cache with expiration tests.")
        assert first.status_code == 201
        assert first.headers["x-sarvam-teaching-stage"] == "intake_details"
        assert first.headers["x-sarvam-missing-intake"] == "deadline,impact"
        assert "[LOKA INTAKE DETAILS]" in first.json()["body"]
        assert "[LOKA TEACHING TURN: clarify_answer]" in first.json()["body"]
        assert "deadline" in first.json()["body"].lower()
        assert "impact" in first.json()["body"].lower()

        partial = send(client, "48 hours")
        assert partial.headers["x-sarvam-teaching-stage"] == "intake_details"
        assert partial.headers["x-sarvam-missing-intake"] == "impact"
        assert "deadline" not in partial.json()["body"].split("User Message:")[0].lower()

        ready = send(client, "low impact, personal project")
        assert ready.headers["x-sarvam-teaching-stage"] == "design_question"
        assert ready.headers["x-sarvam-teaching-mode"] == "teaching_mode"
        assert "[LOKA TEACHING TURN: design_question]" in ready.json()["body"]
        assert "Build a Python TTL cache" in ready.json()["body"]


def test_chat_task_missing_only_impact_then_high_impact_routes_direct(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        first = send(client, "Build a Python TTL cache. Deadline: 5 hours.")
        assert first.headers["x-sarvam-teaching-stage"] == "intake_details"
        assert first.headers["x-sarvam-missing-intake"] == "impact"

        done = send(client, "production")
        assert done.headers["x-sarvam-teaching-stage"] == "released"
        assert done.headers["x-sarvam-teaching-mode"] == "direct_helping"
        assert "Original Task:\nBuild a Python TTL cache." in done.json()["body"]


def test_chat_task_missing_only_deadline_asks_deadline_and_can_cancel(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        first = send(client, "Build a Python TTL cache. Low impact personal project.")
        assert first.headers["x-sarvam-teaching-stage"] == "intake_details"
        assert first.headers["x-sarvam-missing-intake"] == "deadline"

        cancelled = send(client, "cancel")
        assert cancelled.headers["x-sarvam-teaching-stage"] == "released"
        assert "cancelled" in cancelled.json()["body"].lower()


def test_chat_task_with_urgent_deadline_reply_bypasses_classroom(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        first = send(client, "Build a Python TTL cache.")
        assert first.headers["x-sarvam-teaching-stage"] == "intake_details"
        done = send(client, "30 minutes, low impact")
        assert done.headers["x-sarvam-teaching-stage"] == "released"
        assert done.headers["x-sarvam-teaching-mode"] == "direct_helping"


def test_chat_headers_satisfy_deadline_and_impact(tmp_path):
    backend = Backend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        resp = send(
            client,
            "Build a Python TTL cache.",
            headers={"x-loka-deadline-hours": "48", "x-loka-risk-score": "0.35"},
        )
        assert resp.headers["x-sarvam-teaching-mode"] == "teaching_mode"
        assert "[LOKA TEACHING TURN: design_question]" in resp.json()["body"]
