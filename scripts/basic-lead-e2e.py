"""Live acceptance check: generated general lessons, real Priya and real coding tasks."""
import argparse
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
AGENT = "761482ac-b71f-461c-aeb8-d4c029de5267"
CHAT = f"/api/world/agents/{AGENT}/messages"
REPORT = ROOT / "basic-lead-e2e.json"
DATABASE = ROOT / "sarvam_service/data/teaching_flows.sqlite3"
TASKS = [
    ("Basic Lead E2E: house-price regression", "Build a small Python house-price predictor using linear regression on synthetic data. Include missing-value handling, a reproducible train/test split, a training-mean baseline, MAE and R-squared, and tests for leakage and prediction shape. Use NumPy and scikit-learn if available; do not install packages. This is a personal scratch project. Use a new scratch folder only. Do not initialize Git, commit, push or modify existing projects."),
    ("Basic Lead E2E: streaming CSV import", "Build a Python standard-library CSV importer for records with id, name and nonnegative integer age. Stream rows without loading the whole file. Reject invalid rows with their row number, continue importing valid rows and report counts. Duplicate IDs must be skipped after their first valid occurrence. Include deterministic unittest tests for valid rows, missing columns, invalid ages and duplicates. This is a personal scratch project. Use a new scratch folder only. Do not initialize Git, commit, push or modify existing projects."),
]
parser = argparse.ArgumentParser()
parser.add_argument("--base-url", default="http://127.0.0.1:8083")
parser.add_argument("--resume", action="store_true")
args = parser.parse_args()
report = json.loads(REPORT.read_text()) if args.resume and REPORT.exists() else {"checks": [], "journeys": []}
client = httpx.Client(base_url=args.base_url, headers={"x-loka-app-session": (ROOT / "workspace/target/local-dev/app-session.key").read_text().strip(), "x-loka-test-run": "true"}, timeout=180)


def save():
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False))


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    report["checks"].append(name)
    print("PASS", name, flush=True)
    save()


def get(path, **kwargs):
    result = client.get(path, **kwargs)
    result.raise_for_status()
    return result.json()


def flow(root):
    with sqlite3.connect(DATABASE) as db:
        row = db.execute("SELECT data FROM teaching_flows WHERE scope=?", (f"lesson:{root}",)).fetchone()
    return json.loads(row[0])


def question_ready(root):
    limit = time.monotonic() + 110
    state = flow(root)
    if state["lead"].get("error"):
        raise AssertionError(state["lead"]["error"])
    expected = get(f"/api/sarvam/classrooms/{root}")["question"]["question"]
    while time.monotonic() < limit:
        rows = get(CHAT, params={"limit": 200})
        replies = [m for m in rows if m["author_kind"] == "agent" and m["created_at"] > state["sent_at"] and (expected in m.get("body", "") or m.get("input_label") == "Design decision") and "?" in m.get("body", "")]
        if replies:
            return replies[-1]
        time.sleep(1)
    raise AssertionError("Agent did not present the current generated question")


def submit(journey, text, action="answer", option=None):
    root = journey["classroom_id"]
    state = get(f"/api/sarvam/classrooms/{root}")
    payload = {"body": text, "teaching": {"event_id": str(uuid4()), "question_id": state["question_id"], "revision": state["revision"], "action": action}}
    if option:
        payload["teaching"]["option_id"] = option
    response = client.post(CHAT, headers={"x-loka-classroom": root}, json=payload)
    response.raise_for_status()
    journey["turns"].append({"text": text, "action": action, "stage": response.headers.get("x-sarvam-teaching-stage"), "message_id": response.json()["id"]})
    save()
    return payload, response


def task(journey):
    return next(t for t in get("/api/world/quests") if t["id"] == journey["task_id"])


try:
    before = get("/api/sarvam/learning/history")
    for index, (title, description) in enumerate(TASKS):
        if index < len(report["journeys"]):
            journey = report["journeys"][index]
            if journey.get("status") in ("done", "released"):
                continue
        else:
            response = client.post("/api/tasks", json={"title": title, "description": description, "assigned_agent_id": AGENT,
                "intake": {"deadline_at": (datetime.now(timezone.utc) + timedelta(hours=48)).isoformat(), "task_type": "personal", "risk_score": .35}})
            response.raise_for_status()
            created = response.json()
            journey = {"title": title, "task_id": created["id"], "classroom_id": created["intake"]["classroom_id"], "turns": []}
            report["journeys"].append(journey)
            save()
            check(f"{index}: ordinary task enters Lead without a teaching instruction", created["intake"]["mode"] == "teaching_mode" and bool(journey["classroom_id"]))
        root = journey["classroom_id"]
        state = get(f"/api/sarvam/classrooms/{root}")
        check(f"{index}: generated multi-concept plan is available", state["total"] >= 2 and not state["error"])
        journey["skills"] = [d["skill_id"] for d in flow(root)["lead"]["plan"]["decisions"]]
        if not journey.get("wrong_checked"):
            question_ready(root)
            check(f"{index}: task stays unassigned while waiting", task(journey).get("assigned_agent_id") is None)
            decision = next(d for d in flow(root)["lead"]["plan"]["decisions"] if d["id"] == state["question"]["decision_id"])
            wrong = next(o for o in decision["options"] if not o["acceptable"])
            submit(journey, f"{wrong['id']}. {wrong['text']}", option=wrong["id"])
            after = get(f"/api/sarvam/classrooms/{root}")
            check(f"{index}: wrong choice gives feedback without resolving decision", after["completed"] == 0 and bool(after["feedback"]) and task(journey).get("assigned_agent_id") is None)
            journey["wrong_checked"] = True
            save()
        if index == 0 and not journey.get("uncertainty_checked"):
            question_ready(root)
            submit(journey, "I don't know yet. Please explain with a smaller example.", action="uncertainty")
            after = get(f"/api/sarvam/classrooms/{root}")
            check("Uncertainty gets an explanation and another focused MCQ", after["completed"] == 0 and bool(after["question"]["explanation"]) and len(after["question"]["options"]) == 4)
            journey["uncertainty_checked"] = True
            save()
        while True:
            state = get(f"/api/sarvam/classrooms/{root}")
            if state["status"] == "released":
                break
            question_ready(root)
            check(f"{index}: question {state['completed'] + 1} is task-specific and has four choices", len(state["question"]["options"]) == 4 and state["question"]["context"] != description)
            decision = next(d for d in flow(root)["lead"]["plan"]["decisions"] if d["id"] == state["question"]["decision_id"])
            correct = next(o for o in decision["options"] if o["acceptable"])
            if index == 0 and not journey.get("custom_checked"):
                text = correct["text"] + ". " + correct["feedback"]
                submitted, response = submit(journey, text)
                after = get(f"/api/sarvam/classrooms/{root}")
                check("Prism assesses a custom answer against its generated rubric", after["completed"] == state["completed"] + 1)
                journey["custom_checked"] = True
            else:
                submitted, response = submit(journey, f"{correct['id']}. {correct['text']}", option=correct["id"])
            replay = client.post(CHAT, headers={"x-loka-classroom": root}, json=submitted)
            check(f"{index}: answer retry does not advance twice", replay.status_code == 201 and replay.json()["id"] == response.json()["id"])
            save()
        check(f"{index}: final plan releases the existing task", len([t for t in get('/api/world/quests') if t['id'] == journey['task_id']]) == 1 and task(journey).get("assigned_agent_id") == AGENT)
        journey["status"] = "released"
        save()
    for index, journey in enumerate(report["journeys"]):
        limit = time.monotonic() + 300
        while time.monotonic() < limit:
            current = task(journey)
            if current["status"] in ("done", "failed", "cancelled"):
                journey["task_result"] = current
                break
            time.sleep(2)
        check(f"{index}: real coding agent finishes implementation", task(journey)["status"] == "done")
        journey["status"] = "done"
        save()
    check("Different tasks produced different concept plans", report["journeys"][0]["skills"] != report["journeys"][1]["skills"])
    check("Simulated answers did not add personal learning contributions", before == get("/api/sarvam/learning/history"))
    report["status"] = "passed"
except Exception as exc:
    report["status"] = "failed"
    report["error"] = str(exc)
    raise
finally:
    save()
    client.close()
