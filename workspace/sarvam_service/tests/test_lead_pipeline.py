import copy
import json
from uuid import uuid4

import httpx
import pytest

from config import get_settings
from lead_pipeline import Plan, public_lead
from sarvam_client import SarvamError
from teaching_flow import TeachingFlowStore
from test_service import FakeSarvamClient, make_test_client
from test_task_intake import TaskBackend, task_payload
from test_teaching_flow import PATH, send


TASK = "Build a CSV importer with validation, streaming and duplicate handling. Deadline: 48 hours. Low impact personal project."


def fixture_plan(task=TASK):
    decisions = []
    for index, name in enumerate(("validation", "streaming", "duplicate_handling")):
        decisions.append({
            "id": f"decide_{name}", "component": name.replace("_", " "), "skill_id": name,
            "skill_name": name.replace("_", " ").title(), "requirement_excerpt": task.split(".")[0],
            "objective": f"Choose a concrete {name} strategy for this import.",
            "explanation": "Separate valid records from invalid records before applying any durable changes.",
            "example": "For a row with a missing required ID, record a validation error rather than changing stored data.",
            "context": f"This importer needs {name}. It must preserve valid data and report errors to the caller.",
            "question": f"For this import's {name} decision, which approach preserves valid data and reports errors?",
            "options": [
                {"id": "A", "text": "Validate the record and report an explicit error before writing", "acceptable": True, "feedback": "Validation before writing preserves valid data and makes the error observable."},
                {"id": "B", "text": "Write unvalidated records and ignore all errors", "acceptable": False, "feedback": "Ignoring validation can corrupt stored data and hide an import failure. Validate before writing."},
                {"id": "C", "text": "Delete all existing data when any record is invalid", "acceptable": False, "feedback": "Deleting unrelated data violates the requirement to preserve valid data."},
                {"id": "D", "text": "Report success without checking whether any record was imported", "acceptable": False, "feedback": "Reporting success without checking records hides failures from the caller."},
            ],
            "rubric": ["Preserves valid records and reports errors before a bad write."],
            "depends_on": [] if index == 0 else [decisions[-1]["id"]],
            "default_resolution": "Validate each record before writing and report invalid records explicitly.",
        })
    return {"title": "CSV import design", "constraints": ["Preserve valid data"], "assumptions": [], "decisions": decisions}


class Provider(FakeSarvamClient):
    def __init__(self):
        super().__init__(get_settings())
        self.tasks = []
        self.kind = "valid_answer"
        self.fail = False
        self.bad_plan = False

    async def teaching_json(self, contract, instructions, data):
        if self.fail:
            raise SarvamError("Provider unavailable")
        if contract.__name__ == "Plan":
            self.tasks.append(data["task"])
            plan = fixture_plan(data["task"])
            if self.bad_plan:
                plan["decisions"][0]["requirement_excerpt"] = "not present in original request"
            return plan
        if contract.__name__ == "QualityReview":
            return {"approved": True, "issues": []}
        if contract.__name__ == "Feedback":
            return {"explanation": "The proposed decision preserves valid records and makes failures visible.", "resolution": "Validate before writing and return explicit errors."}
        if contract.__name__ == "Scaffold":
            return {key: data["decision"][key] for key in ("explanation", "example", "context", "question", "options", "rubric")}
        raise AssertionError(contract.__name__)

    async def assess_teaching_response(self, **kwargs):
        if self.fail:
            raise SarvamError("Prism unavailable")
        return {"kind": self.kind, "criteria": [{"criterion": "Preserves valid records", "result": "met"}], "source": "sarvam_prism"}


def state(tmp_path):
    return TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get(f"learner-one:{PATH}")


def ask(backend, flow):
    backend.question(public_lead(flow["lead"])["question"]["question"])


def answer(client, flow, text="A", **fields):
    payload = {"body": text, "teaching": {"event_id": str(uuid4()), "question_id": flow["lead"]["question_id"], "revision": flow["lead"]["revision"], **fields}}
    return client.post(PATH, json=payload), payload


@pytest.mark.parametrize("option", ["A", "B", "C", "D"])
def test_design_decision_card_accepts_options_without_question_mark(tmp_path, option):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        backend.question("Choose A, B, C, D, or E: Write my own answer.")
        backend.rows[-1]["input_label"] = "Design decision"
        visible = client.get(f"/api/sarvam/classrooms/{flow['root_message_id']}").json()
        assert visible["question"]
        response, submitted = answer(client, flow, option, option_id=option, input_method="option")
        assert response.status_code == 201
        assert state(tmp_path)["lead"]["revision"] > flow["lead"]["revision"]
        assert backend.assignments == []
        assert client.post(PATH, json=submitted).json() == response.json()


@pytest.mark.parametrize("text, label", [("Choose A, B, C, D, or E.", None), ("Approve deployment?", "Permission")])
def test_unrelated_agent_card_does_not_unlock_classroom(tmp_path, text, label):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        backend.question(text)
        backend.rows[-1]["input_label"] = label
        response = send(client, "A")
        assert response.status_code == 409
        assert state(tmp_path) == flow


@pytest.mark.parametrize("agent", ["priya", "sqlite-guardian", "61558555-f452-47f5-a310-0b484ecdd1d7"])
@pytest.mark.parametrize("hours, mode", [(48, "lead"), (16, "partial_assist")])
@pytest.mark.parametrize("caption", [None, "Select an answer below.", "अपना उत्तर चुनें।"])
def test_structured_classroom_readiness_is_independent_of_agent_and_caption(tmp_path, agent, hours, mode, caption):
    backend, provider = TaskBackend(), Provider()
    path = f"/api/world/agents/{agent}/messages"
    scope = f"learner-one:{path}"
    store = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3")
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        opened = client.post(path, json={"body": TASK.replace("48 hours", f"{hours} hours")})
        assert opened.status_code == 201
        flow = store.get(scope)
        assert public_lead(flow["lead"])["mode"] == mode
        if caption:
            backend.question(caption)
            # No special label and no exact copy of the structured question.
        response = client.post(path, headers={"x-loka-classroom": flow["root_message_id"]}, json={
            "body": "A", "teaching": {"event_id": str(uuid4()), "question_id": flow["lead"]["question_id"],
                "revision": flow["lead"]["revision"], "option_id": "A", "input_method": "option"},
        })
        assert response.status_code == 201
        assert store.get(scope)["lead"]["revision"] > flow["lead"]["revision"]
        assert backend.assignments == []


@pytest.mark.parametrize("text, fields", [
    ("B", {"option_id": "B", "input_method": "option"}),
    ("C", {"option_id": "C", "input_method": "option"}),
    ("D", {"option_id": "D", "input_method": "option"}),
    ("Validate records before writing and report bad data", {"input_method": "text"}),
    ("Validate records before writing and report bad data", {"input_method": "voice"}),
    ("I am not sure", {"action": "uncertainty"}),
    ("Explain the question", {"action": "clarification"}),
    ("The question needs more context", {"action": "question_feedback"}),
])
def test_all_classroom_input_types_use_structured_question_state(tmp_path, text, fields):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        # No agent mirror exists. The UI already has the structured question.
        response, _ = answer(client, flow, text, **fields)
        assert response.status_code == 201
        assert backend.assignments == []


@pytest.mark.parametrize("field, value", [("question_id", "another-question"), ("revision", 999)])
def test_structured_readiness_still_rejects_stale_question_identity(tmp_path, field, value):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        before = state(tmp_path)
        response, _ = answer(client, before, "A", **{field: value})
        assert response.status_code == 409
        assert state(tmp_path) == before


def test_structured_readiness_survives_restart_and_rejects_other_chats(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        payload = {"body": "A", "teaching": {"event_id": str(uuid4()), "question_id": flow["lead"]["question_id"], "revision": flow["lead"]["revision"], "option_id": "A"}}
        assert client.post("/api/world/agents/another-agent/messages", json=payload).status_code == 409
        assert state(tmp_path) == flow
        response = client.post(PATH, json=payload)
        assert response.status_code == 201
        assert client.post(PATH, json=payload).json() == response.json()


def test_structured_answers_cannot_advance_a_lesson_without_a_ready_question(tmp_path):
    backend, provider = TaskBackend(), Provider()
    provider.bad_plan = True
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        before = state(tmp_path)
        assert public_lead(before["lead"])["question"] is None
        response, _ = answer(client, before, "A", option_id="A")
        assert response.status_code == 409
        assert state(tmp_path) == before


def test_structured_question_readiness_does_not_accept_invalid_options(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        before = state(tmp_path)
        response, _ = answer(client, before, "E", option_id="E", input_method="option")
        assert response.status_code == 422
        assert state(tmp_path) == before


def test_plan_decisions_control_release_and_task_history(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        payload = task_payload()
        payload.update(title="CSV importer", description=TASK)
        root = client.post("/api/tasks", json=payload).json()
        assert root["intake"]["classroom_id"]
        assert len(backend.tasks) == 1 and backend.assignments == []
        flow = state(tmp_path)
        visible = client.get(f"/api/sarvam/classrooms/{flow['root_message_id']}").json()
        assert visible["total"] == 3
        assert "acceptable" not in json.dumps(visible)
        assert "rubric" not in backend.posts[-1]["body"]
        for index in range(3):
            flow = state(tmp_path)
            ask(backend, flow)
            response, submitted = answer(client, flow)
            assert response.status_code == 201
            assert state(tmp_path)["lead"]["resolved"]
            if index < 2:
                assert backend.assignments == []
                assert state(tmp_path)["stage"] != "released"
        assert backend.assignments == [root["id"]]
        assert len(backend.tasks) == 1
        brief = backend.tasks[root["id"]]["handoff_note"]
        assert brief.startswith("Implementation brief\n\n" + state(tmp_path)["task"])
        assert TASK in brief
        assert "Agreed implementation:" in brief
        assert "Preserve valid data" in brief
        for entry in state(tmp_path)["lead"]["resolved"].values():
            assert entry["resolution"] in brief
        assert "lesson_id" not in brief and "question_id" not in brief
        assert client.post(PATH, json=submitted).json() == response.json()
        assert backend.assignments == [root["id"]]
        history = client.get("/api/sarvam/learning/history").json()
        assert len(history["contributions"]) == 3
        assert all(c["outcome"] == "learning_exposure" for c in history["contributions"])
        assert all("answer" not in c and "evidence_excerpt" not in c for c in history["contributions"])
        assert all(s["tasks_practiced"] == 1 for s in history["skills"].values())
        assert all(s["learning_exposures"] == 1 for s in history["skills"].values())


def test_wrong_answer_uncertainty_and_clarification_do_not_release(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        ask(backend, flow)
        response, _ = answer(client, flow, "B", option_id="B")
        assert response.status_code == 201
        assert state(tmp_path)["lead"]["resolved"] == {}
        assert "corrupt" in state(tmp_path)["lead"]["feedback"]
        for action in ("uncertainty", "clarification", "question_feedback"):
            flow = state(tmp_path)
            ask(backend, flow)
            response, _ = answer(client, flow, "Please explain", action=action)
            assert response.status_code == 201
            assert state(tmp_path)["lead"]["resolved"] == {}
        assert backend.assignments == []
        assert len(client.get("/api/sarvam/learning/history").json()["contributions"]) == 1


def test_custom_response_classification_and_provider_failure(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        ask(backend, flow)
        provider.kind = "clarification"
        response, _ = answer(client, flow, "I need more context about this concept")
        assert response.status_code == 201
        assert state(tmp_path)["lead"]["resolved"] == {}
        assert client.get("/api/sarvam/learning/history").json()["contributions"] == []
        flow = state(tmp_path)
        ask(backend, flow)
        provider.fail = True
        response, _ = answer(client, flow, "Validate each record first")
        assert response.status_code == 503
        assert response.json()["assessment_status"] == "unverified"
        assert state(tmp_path) == flow


def test_restart_stale_event_and_user_isolation(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        old = state(tmp_path)
        ask(backend, old)
        response, payload = answer(client, old)
        assert response.status_code == 201
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        assert client.post(PATH, json=payload).json() == response.json()
        payload["teaching"]["event_id"] = str(uuid4())
        assert client.post(PATH, json=payload).status_code == 409
        backend.owner = "another-learner"
        assert client.get(f"/api/sarvam/classrooms/{old['root_message_id']}").status_code == 404
        assert client.get("/api/sarvam/learning/history").json()["contributions"] == []


def test_skip_only_credits_discussed_concepts_and_cancels_safely(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        ask(backend, flow)
        answer(client, flow)
        flow = state(tmp_path)
        response, _ = answer(client, flow, "skip teaching", action="skip")
        assert response.status_code == 201
        assert state(tmp_path)["stage"] == "released"
        assert len(client.get("/api/sarvam/learning/history").json()["contributions"]) == 1
        assert len([v for v in state(tmp_path)["lead"]["resolved"].values() if v["source"] == "ai"]) == 2


def test_bad_plan_never_falls_back_to_generic_questions(tmp_path):
    backend, provider = TaskBackend(), Provider()
    provider.bad_plan = True
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        response = send(client, TASK)
        assert response.status_code == 201
        assert state(tmp_path)["lead"]["status"] == "error"
        assert len(provider.tasks) == 2
        assert "Retry teaching" in response.json()["body"]
        assert "What components and data flow" not in response.json()["body"]
        assert backend.assignments == []


def test_failure_to_deliver_does_not_advance_or_credit(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        ask(backend, flow)
        backend.fail_post = True
        response, payload = answer(client, flow)
        assert response.status_code == 503
        assert state(tmp_path) == flow
        assert client.get("/api/sarvam/learning/history").json()["contributions"] == []
        backend.fail_post = False
        assert client.post(PATH, json=payload).status_code == 201


def test_marked_tests_exclude_contributions_and_urgent_tasks_bypass_lead(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK, headers={"x-loka-test-run": "true"})
        flow = state(tmp_path)
        ask(backend, flow)
        answer(client, flow)
        assert client.get("/api/sarvam/learning/history").json()["contributions"] == []
        answer(client, state(tmp_path), "cancel", action="cancel")
        response = send(client, TASK.replace("48 hours", "1 hour"))
        assert response.headers["x-sarvam-teaching-mode"] == "direct_helping"
        assert len(provider.tasks) == 1


def test_operational_answer_never_becomes_lead_evidence(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        before = state(tmp_path)
        backend.question("Approve deployment?")
        payload = {"body": "Approve deployment", "answers": backend.rows[-1]["id"]}
        assert client.post(PATH, json=payload).status_code == 201
        assert backend.posts[-1] == payload
        assert state(tmp_path) == before


def test_generation_receives_arbitrary_task_not_a_topic_template(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        for task in (TASK, "Build a retrying webhook dispatcher with idempotent delivery. Deadline: 48 hours. Low impact personal project."):
            send(client, task)
            assert provider.tasks[-1] == task
            assert state(tmp_path)["lead"]["plan"]["decisions"][0]["requirement_excerpt"] in task
            answer(client, state(tmp_path), "cancel", action="cancel")


def test_delivery_recovery_reconciles_existing_message_without_duplicate(tmp_path):
    class UncertainBackend(TaskBackend):
        uncertain = False

        def __call__(self, request):
            response = super().__call__(request)
            if self.uncertain and request.method == "POST" and request.url.path == PATH:
                self.uncertain = False
                raise httpx.ReadTimeout("Lost acknowledgement", request=request)
            return response

    backend, provider = UncertainBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        flow = state(tmp_path)
        ask(backend, flow)
        backend.uncertain = True
        response, payload = answer(client, flow)
        assert response.status_code == 502
        count = len(backend.posts)
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        response = client.post(PATH, json=payload)
        assert response.status_code == 201
        assert len(backend.posts) == count
        assert len(state(tmp_path)["lead"]["resolved"]) == 1


def test_partial_assist_proposes_plan_and_only_credits_selected_gaps(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        response = send(client, TASK.replace("48 hours", "16 hours"))
        assert response.headers["x-sarvam-teaching-mode"] == "partial_assist"
        visible = public_lead(state(tmp_path)["lead"])
        assert visible["mode"] == "partial_assist"
        assert len(visible["proposed_plan"]) == 3
        assert visible["completed"] == 1
        for _ in range(2):
            flow = state(tmp_path)
            ask(backend, flow)
            assert answer(client, flow)[0].status_code == 201
        assert state(tmp_path)["stage"] == "released"
        contributions = client.get("/api/sarvam/learning/history").json()["contributions"]
        assert len(contributions) == 2
        assert all(c["mode"] == "partial_assist" for c in contributions)


def test_chat_release_creates_and_assigns_one_task_without_agent_creation(tmp_path):
    backend, provider = TaskBackend(), Provider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        send(client, TASK)
        for _ in range(3):
            flow = state(tmp_path)
            ask(backend, flow)
            response, payload = answer(client, flow)
            assert response.status_code == 201
        assert len(backend.tasks) == 1
        task_id = state(tmp_path)["task_id"]
        assert backend.assignments == [task_id]
        assert backend.tasks[task_id]["handoff_note"].startswith("Implementation brief\n\n" + TASK)
        assert client.post(PATH, json=payload).status_code == 201
        assert len(backend.tasks) == 1
        assert backend.assignments == [task_id]
