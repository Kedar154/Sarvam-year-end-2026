from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import httpx
import pytest

from test_service import make_test_client
from test_teaching_flow import Backend, send
from test_teaching_flow import PATH
from task_intake import parse_deadline_hours, parse_impact, parse_short_deadline_hours
from teaching_flow import TeachingFlowStore


class TaskBackend(Backend):
    def __init__(self):
        super().__init__()
        self.tasks = {}
        self.assignments = []
        self.fail_assignment = False

    def __call__(self, request):
        path = request.url.path
        if not self.authorized:
            return super().__call__(request)
        if request.method == "GET" and path == "/api/world/agents/priya":
            return httpx.Response(200, json={"id": "priya"})
        if path == "/api/tasks" and request.method == "POST":
            task = {"id": str(uuid4()), "status": "todo", **json.loads(request.content)}
            self.tasks[task["id"]] = task
            if task.get("assigned_agent_id"):
                self.assignments.append(task["id"])
            return httpx.Response(201, json=task)
        if path.startswith("/api/tasks/") and request.method == "PATCH":
            task_id = path.rsplit("/", 1)[1]
            patch = json.loads(request.content)
            if patch.get("assigned_agent_id"):
                if self.fail_assignment:
                    return httpx.Response(503, json={"error": "unavailable"})
                self.assignments.append(task_id)
            self.tasks[task_id].update(patch)
            return httpx.Response(200, json={"ok": True})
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
        assert len(backend.assignments) == 1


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
