from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import httpx
import pytest

from test_service import make_test_client
from test_teaching_flow import Backend, send
from test_teaching_flow import PATH
from task_intake import is_task_request, parse_deadline_hours, parse_impact, parse_short_deadline_hours
from teaching_flow import TeachingFlowStore


class TaskBackend(Backend):
    def __init__(self):
        super().__init__()

    def __call__(self, request):
        path = request.url.path
        if not self.authorized:
            return super().__call__(request)
        if request.method == "GET" and path == "/api/world/agents/priya":
            return httpx.Response(200, json={"id": "priya"})
        return super().__call__(request)


def task_payload(hours=48, **context):
    return {"title": "Linear regression baseline", "description": "Predict housing prices with a reproducible train/test split. Do not commit or push.", "assigned_agent_id": "priya", "intake": {
        "topic": "linear_regression", "deadline_at": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(), "task_type": "personal", "risk_score": .35, **context,
    }}


def test_panel_waits_and_reuses_existing_task(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = client.post("/api/tasks", json=task_payload())
        assert response.status_code == 201
        task = response.json()
        task_id = task["id"]
        assert task["intake"]["classroom_id"] == backend.rows[0]["id"]
        assert backend.tasks[task_id]["assigned_agent_id"] is None
        assert backend.assignments == []
        assert client.patch(f"/api/tasks/{task_id}", json={"assigned_agent_id": "priya"}).status_code == 409
        assert client.post("/api/tasks", json=task_payload()).status_code == 409
        assert send(client, "Use a held-out test set to measure generalization").status_code == 409
        backend.question("How should training and evaluation data be separated?")
        assert send(client, "Split before fitting preprocessing so the test data remains unseen").status_code == 201
        assert backend.assignments == []
        backend.question("What failure case would you check?")
        answer = "Compare train and test errors to identify overfitting and inspect residuals"
        final = send(client, answer)
        assert final.status_code == 201
        assert backend.assignments == [task_id]
        assert len(backend.tasks) == 1
        assert "Do not create another task" in final.json()["body"]
        assert "Split before fitting" in backend.tasks[task_id]["handoff_note"]
        send(client, answer)
        assert backend.assignments == [task_id]


def test_shared_evaluation_for_chat_and_panel(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        panel = client.post("/api/tasks", json=task_payload(hours=1)).json()
        chat = send(client, "Build a linear regression baseline. Deadline: 1 hour. Low impact personal project.")
        assert panel["intake"]["mode"] == chat.headers["x-sarvam-teaching-mode"] == "direct_helping"
        assert panel["intake"]["topic"] == "linear_regression"
        assert len(backend.assignments) == 2


@pytest.mark.parametrize("context", [{"risk_score": .9}, {"task_type": "production"}])
def test_risk_and_environment_affect_decision(tmp_path, context):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = client.post("/api/tasks", json=task_payload(hours=5, **context))
        assert response.status_code == 201
        assert response.json()["intake"]["mode"] == "direct_helping"
        assert len(backend.assignments) == 1


@pytest.mark.parametrize("metadata", [{"risk_score": 2}, {"task_type": "unknown"}, {"topic": ""}, {"deadline_at": "2020-01-01T00:00:00Z"}, {"deadline_at": "2030-01-01T00:00:00"}])
def test_invalid_intake_never_creates_task(tmp_path, metadata):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert client.post("/api/tasks", json=task_payload(**metadata)).status_code == 422
        assert backend.tasks == {}


def test_skip_and_assignment_retry_survive_restart(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        task = client.post("/api/tasks", json=task_payload()).json()
        backend.fail_assignment = True
        assert send(client, "skip teaching").status_code == 502
        assert backend.assignments == []
    backend.fail_assignment = False
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, "skip teaching").status_code == 201
        assert backend.assignments == [task["id"]]
        assert len(backend.posts) == 2


def test_cancellation_and_failed_classroom_do_not_start_work(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        task = client.post("/api/tasks", json=task_payload()).json()
        assert send(client, "cancel teaching").status_code == 201
        assert backend.tasks[task["id"]]["status"] == "cancelled"
        assert backend.assignments == []
        backend.fail_post = True
        assert client.post("/api/tasks", json=task_payload()).status_code == 502
        assert all(t["status"] == "cancelled" for t in backend.tasks.values())
        assert backend.assignments == []


def test_unauthorized_submission_does_not_evaluate_or_create(tmp_path):
    backend = TaskBackend()
    backend.authorized = False
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert client.post("/api/tasks", json=task_payload()).status_code == 401
        assert backend.tasks == {}
        assert client.get("/api/sarvam/skills/learner-one").json()["topics"] == {}


@pytest.mark.parametrize("text", ["Train a linear regression model. Deadline: 48 hours.", "Fit a least squares baseline for the housing dataset.", "I need a reproducible regression baseline."])
def test_chat_ml_task_intents_enter_intake(tmp_path, text):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = send(client, text)
        assert response.status_code == 201
        assert response.headers["x-sarvam-teaching-stage"] == "intake_details"
        assert "[LOKA INTAKE DETAILS]" in response.json()["body"]


def test_partial_assist_also_opens_classroom(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = client.post("/api/tasks", json=task_payload(hours=16))
        assert response.status_code == 201
        assert response.json()["intake"]["mode"] == "partial_assist"
        assert response.json()["intake"]["classroom_id"]
        assert backend.assignments == []


def test_omitted_topic_and_task_type_infer_and_default(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        payload = task_payload()
        del payload["intake"]["topic"]
        del payload["intake"]["task_type"]
        response = client.post("/api/tasks", json=payload)
        assert response.status_code == 201
        assert response.json()["intake"]["topic"] == "linear_regression"
        assert response.json()["intake"]["classroom_id"]
        assert backend.assignments == []


@pytest.mark.parametrize("description", [
    "Personal project with no production impact.",
    "Personal project, not a production app.",
    "Personal project without payments.",
    "Personal project with no risk of data loss.",
])
def test_negated_risk_does_not_override_personal_impact(description):
    assert parse_impact(description) == (.35, "personal")
    assert parse_impact(description, allow_short=True) == (.35, "personal")


@pytest.mark.parametrize("description, expected", [
    ("Personal project with no production impact, but data loss is possible.", (.9, "staging")),
    ("Low impact personal project, but handles real payments.", (.9, "production")),
    ("No production impact, but shared service affects others.", (.65, "staging")),
    ("Not high risk.", None),
])
def test_independent_risks_survive_negation(description, expected):
    assert parse_impact(description) == expected


@pytest.mark.parametrize("description, expected", [
    ("Build a TTL cache where values expire in 5 minutes. No rush, personal project.", 168),
    ("Build a TTL cache where values expire in 5 minutes.", None),
    ("Cache entries expire within 2 hours.", None),
    ("I need a cache where values expire in 5 minutes.", None),
    ("Deliver the cache within 3 days. Entries expire in 5 minutes.", 72),
    ("I need it in 2 hours.", 2),
    ("Deadline: 30 minutes from now.", .5),
    ("Deadline: 48 hours. Entries expire in 5 minutes.", 48),
])
def test_deadline_requires_delivery_context(description, expected):
    assert parse_deadline_hours(description) == expected


def test_short_intake_deadlines_do_not_read_embedded_feature_durations():
    assert parse_short_deadline_hours("within 48 hours, low impact") == 48
    assert parse_short_deadline_hours("Low impact, 48 hours") == 48
    assert parse_short_deadline_hours("Low impact, cache entries expire in 5 minutes") is None


@pytest.mark.parametrize("task", [
    "Build a linear regression baseline. Deadline: 48 hours. Personal project with no production impact.",
    "Build a TTL cache where values expire in 5 minutes. No rush, this is a personal project.",
])
def test_intake_regressions_select_teaching_instead_of_direct_helping(tmp_path, task):
    with make_test_client(tmp_path, rust_handler=TaskBackend()) as client:
        response = send(client, task)
        assert response.status_code == 201
        assert response.headers["x-sarvam-teaching-mode"] == "teaching_mode"


def test_explicit_deadline_correction_changes_mode(tmp_path):
    with make_test_client(tmp_path, rust_handler=TaskBackend()) as client:
        send(client, "Build a linear regression baseline. Deadline: 48 hours.")
        response = send(client, "Actually the deadline is 1 hour. Low impact personal project.")
        assert response.headers["x-sarvam-teaching-mode"] == "direct_helping"
        assert response.headers["x-sarvam-teaching-stage"] == "released"


def test_corrections_persist_while_other_details_are_missing(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, "Build a cache. Deadline: 48 hours.")
        response = send(client, "Actually the deadline is 1 hour.")
        assert response.headers["x-sarvam-missing-intake"] == "impact"
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = send(client, "low impact personal project")
        assert response.headers["x-sarvam-teaching-mode"] == "direct_helping"


def test_explicit_impact_correction_replaces_collected_risk_and_environment(tmp_path):
    with make_test_client(tmp_path, rust_handler=TaskBackend()) as client:
        send(client, "Build a cache. High impact production system.")
        response = send(client, "Actually this is a low impact personal project. Deadline: 48 hours.")
        assert response.headers["x-sarvam-teaching-mode"] == "teaching_mode"


def test_pending_intake_preserves_operational_reply_and_state(tmp_path):
    backend = TaskBackend()
    store = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3")
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, "Build a regression model.")
        before = store.get(f"learner-one:{PATH}")
        payload = {"body": "Approve deployment in 1 hour. Production.", "answers": "permission-card"}
        response = client.post(PATH, json=payload)
        assert response.status_code == 201
        assert backend.posts[-1] == payload
        assert "x-sarvam-teaching-stage" not in response.headers
        assert store.get(f"learner-one:{PATH}") == before
        assert client.get("/api/sarvam/skills/learner-one").json()["topics"] == {}


def test_pending_intake_accepts_its_own_question_card(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, "Build a regression model.")
        backend.question("What are the deadline and impact?")
        backend.rows[-1]["input_label"] = "Task details"
        response = client.post(PATH, json={"body": "48 hours, low impact", "answers": backend.rows[-1]["id"]})
        assert response.headers["x-sarvam-teaching-stage"] == "design_question"
        assert "answers" not in backend.posts[-1]


EXPENSE_TASK = (
    "Build a command-line tool that reads a CSV of expenses and prints totals by category and a grand total. "
    "The columns are date,category,amount. Use Python's standard library. "
    "Include a sample CSV, running instructions, and useful errors for invalid amounts."
)


class HandoffBackend(TaskBackend):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.fail_creation = False
        self.lose_creation_response = False
        self.lose_assignment_response = False
        self.invalid_task_id = False

    def __call__(self, request):
        self.calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/api/tasks":
            if self.fail_creation:
                return httpx.Response(503, json={"error": "unavailable"})
            response = super().__call__(request)
            if self.lose_creation_response:
                self.lose_creation_response = False
                raise httpx.ReadTimeout("response lost after commit", request=request)
            if self.invalid_task_id:
                return httpx.Response(201, json={"id": "not-a-task-id"})
            return response
        response = super().__call__(request)
        if request.method == "PATCH" and self.lose_assignment_response:
            self.lose_assignment_response = False
            raise httpx.ReadTimeout("response lost after assignment", request=request)
        return response


@pytest.mark.parametrize("card_reply", [False, True])
def test_expense_chat_creates_and_assigns_real_task_before_release(tmp_path, card_reply):
    backend = HandoffBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, EXPENSE_TASK).headers["x-sarvam-teaching-stage"] == "intake_details"
        assert backend.tasks == {}
        answer = "the deadline is 1 hour, the impact is low"
        if card_reply:
            backend.question("What deadline and impact?")
            backend.rows[-1]["input_label"] = "Task details"
            response = client.post(PATH, json={"body": answer, "answers": backend.rows[-1]["id"]})
        else:
            response = send(client, answer)
        assert response.status_code == 201
        task_id, = backend.tasks
        task = backend.tasks[task_id]
        assert backend.assignments == [task_id]
        assert task["assigned_agent_id"] == "priya"
        assert EXPENSE_TASK in task["description"]
        assert answer in task["handoff_note"]
        assert EXPENSE_TASK in task["handoff_note"]
        assert task_id in response.json()["body"]
        assert "Do not create another task" in response.json()["body"]
        assert "answers" not in backend.posts[-1]
        assert backend.calls.index(("POST", "/api/tasks")) < backend.calls.index(("PATCH", f"/api/tasks/{task_id}")) < len(backend.calls) - 1
        assert backend.calls[-1] == ("POST", PATH)
        assert send(client, answer).json() == response.json()
        assert len(backend.tasks) == len(backend.assignments) == 1
        assert len(backend.posts) == 2


def test_complete_direct_request_reuses_task_after_restart(tmp_path):
    backend = HandoffBackend()
    request = EXPENSE_TASK + " Deadline: 1 hour. Low impact personal project."
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = send(client, request)
        assert response.status_code == 201
        task_id, = backend.tasks
        assert task_id in response.json()["body"]
        assert backend.assignments == [task_id]
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, request).json() == response.json()
        assert len(backend.tasks) == len(backend.assignments) == len(backend.posts) == 1


@pytest.mark.parametrize("failure", ["fail_creation", "fail_assignment", "lose_creation_response", "lose_assignment_response", "fail_post"])
def test_failed_direct_handoff_retries_same_task_after_restart(tmp_path, failure):
    backend = HandoffBackend()
    request = EXPENSE_TASK + " Deadline: 1 hour. Low impact personal project."
    setattr(backend, failure, True)
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, request).status_code in (502, 503)
        assert backend.posts == []
        if failure in ("fail_creation", "lose_creation_response", "fail_assignment"):
            assert backend.assignments == []
    setattr(backend, failure, False)
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, request).status_code == 201
        task_id, = backend.tasks
        assert backend.assignments == [task_id]
        assert backend.tasks[task_id]["assigned_agent_id"] == "priya"
        assert task_id in backend.posts[0]["body"]
        assert send(client, request).status_code == 201
        assert len(backend.tasks) == len(backend.assignments) == len(backend.posts) == 1


def test_creation_with_invalid_id_never_assigns_or_notifies_agent(tmp_path):
    backend = HandoffBackend()
    backend.invalid_task_id = True
    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = send(client, EXPENSE_TASK + " Deadline: 1 hour. Low impact.")
        assert response.status_code == 502
        assert "valid task ID" in response.json()["detail"]
        assert backend.assignments == backend.posts == []


def test_cancelled_chat_intake_does_not_create_task(tmp_path):
    backend = HandoffBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, EXPENSE_TASK)
        assert send(client, "cancel").status_code == 201
        assert backend.tasks == {}
        assert backend.assignments == []


def test_unauthorized_direct_chat_does_not_create_task(tmp_path):
    backend = HandoffBackend()
    backend.authorized = False
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, EXPENSE_TASK + " Deadline: 1 hour. Low impact.").status_code == 401
        assert backend.tasks == {}


def test_chat_teaching_skip_creates_one_assigned_task(tmp_path):
    backend = HandoffBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, EXPENSE_TASK + " Deadline: 48 hours. Low impact personal project.")
        assert backend.tasks == {}
        response = send(client, "skip teaching")
        assert response.status_code == 201
        task_id, = backend.tasks
        assert backend.assignments == [task_id]
        assert "Do not create a task yourself" in response.json()["body"]
        assert send(client, "skip teaching").status_code == 201
        assert len(backend.tasks) == len(backend.assignments) == 1


def test_multiturn_details_keep_deadline_in_assigned_brief(tmp_path):
    backend = HandoffBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        send(client, EXPENSE_TASK)
        send(client, "1 hour")
        assert backend.tasks == {}
        assert send(client, "low impact").status_code == 201
        task, = backend.tasks.values()
        assert "Delivery deadline: 1.0 hours" in task["handoff_note"]


def test_lost_assignment_response_does_not_patch_task_twice(tmp_path):
    backend = HandoffBackend()
    request = EXPENSE_TASK + " Deadline: 1 hour. Low impact."
    backend.lose_assignment_response = True
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, request).status_code == 502
        task_id, = backend.tasks
        # The task may already be running by the time its client retries.
        backend.tasks[task_id]["status"] = "in_progress"
        assert send(client, request).status_code == 201
        assert backend.calls.count(("PATCH", f"/api/tasks/{task_id}")) == 1
        assert backend.tasks[task_id]["status"] == "in_progress"


def test_retry_repairs_preexisting_released_intake_without_task(tmp_path):
    backend = HandoffBackend()
    receipt = {"id": str(uuid4()), "body": "Previously forwarded intake details"}
    store = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3")
    store.save(f"learner-one:{PATH}", {
        "stage": "released", "task": EXPENSE_TASK, "answers": [],
        "last_answer": "1 hour, low impact", "receipt": receipt,
    })
    with make_test_client(tmp_path, rust_handler=backend) as client:
        assert send(client, "1 hour, low impact").json() == receipt
        task_id, = backend.tasks
        assert backend.assignments == [task_id]
        assert backend.tasks[task_id]["assigned_agent_id"] == "priya"
        assert send(client, "1 hour, low impact").json() == receipt
        assert len(backend.tasks) == len(backend.assignments) == 1
        assert backend.posts == []


@pytest.mark.parametrize("description, expected", [
    ("I have five days for this college assignment.", 120.0),
    ("Due in two days, please help me design it.", 48.0),
    ("Build a cache due next week.", 168.0),
    ("Finish within a week.", 168.0),
    ("My deadline is 5 days after.", 120.0),
    ("See, my dealdine for this task is 5 days later, so you decide on that basis.", 120.0),
    ("My deadline for this task is 5 days later.", 120.0),
    ("We have 2-3 days to ship this.", 48.0),
    ("Deadline is half an hour.", 0.5),
    ("Initially due in 5 days, actually make it 1 hour.", 1.0),
    ("Fix a crash due to a 5 minute timeout.", None),
    ("Poll the API every 10 minutes and retry with 30 second backoff.", None),
    ("Build a rate limiter with a 1 minute window and 5 minute cooldown.", None),
    ("Cache entries expire 5 minutes later.", None),
])
def test_hardened_deadline_parsing_natural_language_and_corrections(description, expected):
    assert parse_deadline_hours(description) == expected


def test_conversational_followups_do_not_hijack_into_new_task_intake():
    assert is_task_request("I have chanhed the settings , now I want you to try") is False
    assert is_task_request("I changed the Colab sharing to all, can you check again?") is False
    assert is_task_request("I want you to retry that cell") is False
    assert is_task_request("I want you to tell me what we are implementing , I dont think we are on the same page even for what to implement ?") is False
    assert is_task_request("What are we implementing right now?") is False
    assert is_task_request("I need a reproducible regression baseline.") is True
    assert is_task_request("I want to build a Python TTL cache") is True


def test_prism_non_answer_does_not_503_on_split_rubric_criteria():
    import asyncio
    from pathlib import Path
    from config import Settings
    from sarvam_client import SarvamClient

    class FakeResponse:
        status_code = 200
        def json(self):
            return {
                "answers": {
                    "assessment": {"choice": "question_feedback", "probabilities": {"question_feedback": 0.88}},
                    "criterion_0": {"choice": "unclear", "probabilities": {"unclear": 0.51, "missing": 0.49}},
                }
            }

    class FakeClient(SarvamClient):
        async def _post(self, path, *, timeout, retries=0, **kwargs):
            return FakeResponse()

    cfg = Settings(
        sarvam_api_key="test-key",
        sarvam_base_url="https://api.sarvam.ai",
        loka_rust_api_url="http://127.0.0.1:8082",
        port=8081,
        enable_auto_teach_intercept=True,
        prism_timeout_seconds=5.0,
        saaras_timeout_seconds=12.0,
        prism_min_probability=0.55,
        skill_store_path=Path("/tmp/skills.json"),
    )
    res = asyncio.run(FakeClient(cfg).assess_teaching_response(
        task="Test task",
        decision={"question": "Q?", "rubric": ["Criterion 1"]},
        answer="I don't think we are on the same page about what to implement",
    ))
    assert res["kind"] == "question_feedback"


def test_weekday_and_weekend_deadline_parsing():
    monday = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    assert parse_deadline_hours("Submit by Friday.", now=monday) == 96.0
    assert parse_deadline_hours("Need this done by this weekend.", now=monday) == 120.0
    assert parse_deadline_hours("Finish by next Monday.", now=monday) == 168.0


@pytest.mark.parametrize("description, expected", [
    ("This is a college assignment.", (0.35, "personal")),
    ("Just a weekend side project for self-study.", (0.35, "personal")),
    ("Hackathon demo, zero impact if it breaks.", (0.35, "personal")),
    ("Fix checkout flow for live users.", (0.9, "production")),
    ("Database migration on our auth service.", (0.9, "production")),
    ("Deploying to prod tonight.", (0.9, "production")),
    ("Internal team tool on pre-prod.", (0.65, "staging")),
    ("Thought it was personal, actually it's for production.", (0.9, "production")),
    ("Thought it was production, actually it's a low impact side project.", (0.35, "personal")),
    ("Non-production prototype, not customer-facing.", (0.35, "personal")),
])
def test_hardened_impact_parsing_and_inline_corrections(description, expected):
    assert parse_impact(description) == expected


def test_mode_reason_transparency_across_all_three_modes(tmp_path):
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend) as client:
        direct_panel = client.post("/api/tasks", json=task_payload(hours=1)).json()
        assert direct_panel["intake"]["mode"] == "direct_helping"
        assert "1h" in direct_panel["intake"]["mode_reason"]

        direct_chat = send(client, "Fix checkout bug. Deadline: 1 hour. Production.")
        assert direct_chat.status_code == 201
        assert direct_chat.headers["x-sarvam-teaching-mode"] == "direct_helping"
        assert direct_chat.headers["x-sarvam-mode-reason"]
        assert "[LOKA MODE REASON:" in direct_chat.json()["body"]

        assist_panel = client.post("/api/tasks", json=task_payload(hours=16)).json()
        assert assist_panel["intake"]["mode"] == "partial_assist"
        assert assist_panel["intake"]["mode_reason"]

        # Fresh agent chat -> You Lead with mode reason header
        lead_chat = client.post(
            "/api/world/agents/other-agent/messages",
            json={"body": "Build a Python TTL cache. Due next week. College assignment."},
        )
        assert lead_chat.status_code == 201
        assert lead_chat.headers["x-sarvam-teaching-mode"] == "teaching_mode"
        assert lead_chat.headers["x-sarvam-mode-reason"]
