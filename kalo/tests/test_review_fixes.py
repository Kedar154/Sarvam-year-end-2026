"""TDD regression tests for the 8 independent review fixes on parth."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from config import Settings
import app as app_module


def _client(tmp_path: Path, *, db_name: str = "review.db", **overrides) -> tuple[TestClient, object]:
    cfg = Settings(
        sarvam_api_key="",
        runner=overrides.pop("runner", "demo"),
        kalo_db=str(tmp_path / db_name),
        kalo_mock=overrides.pop("kalo_mock", True),
        kalo_mock_prism_fail=overrides.pop("kalo_mock_prism_fail", False),
        kalo_public=overrides.pop("kalo_public", False),
        **overrides,
    )
    fastapi_app = app_module.create_app(settings=cfg)
    return TestClient(fastapi_app), fastapi_app


def test_fix1_deadline_endpoint_saves_and_reruns_rules_without_model_call(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    assert client.post("/profile", json={"id": "beginner"}).status_code == 200

    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144},
    )
    assert created.status_code == 201
    task = created.json()
    assert task["mode"] == "lead"

    tag_spy = AsyncMock(side_effect=AssertionError("tag_and_risk must not be called"))
    chat_spy = AsyncMock(side_effect=AssertionError("chat coach must not be called"))
    with patch("sarvam.prism.tag_and_risk", new=tag_spy), patch(
        "sarvam.chat.generate_level_question", new=chat_spy
    ):
        updated_resp = client.post(f"/tasks/{task['id']}/deadline", json={"hours_left": 1})

    assert updated_resp.status_code == 200
    updated = updated_resp.json()
    assert updated["hours_left"] == 1.0
    assert updated["mode"] == "direct"
    assert updated["rule"] == "urgent"
    assert tag_spy.call_count == 0
    assert chat_spy.call_count == 0

    reloaded = client.get(f"/tasks/{task['id']}").json()
    assert reloaded["hours_left"] == 1.0
    assert reloaded["mode"] == "direct"

    import time
    started = client.post(f"/tasks/{task['id']}/start")
    assert started.status_code == 200
    started_body = started.json()
    for _ in range(100):
        if started_body["state"] != "running":
            break
        time.sleep(0.02)
        started_body = client.get(f"/tasks/{task['id']}").json()
    assert started_body["state"] == "explain"
    assert started_body["result"] is not None


def test_fix2_high_risk_approval_and_reject_and_mode_confirm(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    created = client.post(
        "/tasks",
        json={"text": "Update billing webhook handler", "hours_left": 144, "high_risk": True},
    )
    assert created.status_code == 201
    task = created.json()
    assert task["high_risk"] is True
    assert task["mode"] == "direct"

    # Forcing Assist or You lead on a high-risk task requires explicit confirmation
    no_confirm_assist = client.post(f"/tasks/{task['id']}/mode", json={"mode": "assist"})
    assert no_confirm_assist.status_code == 409
    assert no_confirm_assist.json()["code"] == "confirmation_required"

    no_confirm_lead = client.post(f"/tasks/{task['id']}/mode", json={"mode": "lead"})
    assert no_confirm_lead.status_code == 409
    assert no_confirm_lead.json()["code"] == "confirmation_required"

    confirmed = client.post(
        f"/tasks/{task['id']}/mode",
        json={"mode": "assist", "confirm_high_risk": True},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["mode"] == "assist"

    # Switch back to direct and run -> must stop at awaiting_approval
    back = client.post(f"/tasks/{task['id']}/mode", json={"mode": "direct", "just_do_it": True})
    assert back.status_code == 200

    import time
    started = client.post(f"/tasks/{task['id']}/start")
    assert started.status_code == 200
    waiting = started.json()
    for _ in range(100):
        if waiting["state"] != "running":
            break
        time.sleep(0.02)
        waiting = client.get(f"/tasks/{task['id']}").json()
    assert waiting["state"] == "awaiting_approval"
    assert waiting["approval_status"] == "pending"
    assert waiting["result"] is not None

    # Reject keeps the result and marks it rejected
    rejected = client.post(f"/tasks/{task['id']}/approve", json={"approved": False})
    assert rejected.status_code == 200
    rej = rejected.json()
    assert rej["state"] == "done"
    assert rej["approval_status"] == "rejected"
    assert rej["result"] is not None

    # Second high-risk task -> Approve finishes cleanly
    created2 = client.post(
        "/tasks",
        json={"text": "Update billing retries", "hours_left": 144, "high_risk": True},
    )
    t2 = created2.json()
    w2 = client.post(f"/tasks/{t2['id']}/start").json()
    for _ in range(100):
        if w2["state"] != "running":
            break
        time.sleep(0.02)
        w2 = client.get(f"/tasks/{t2['id']}").json()
    assert w2["state"] == "awaiting_approval"
    approved = client.post(f"/tasks/{t2['id']}/approve", json={"approved": True})
    assert approved.status_code == 200
    app_body = approved.json()
    assert app_body["approval_status"] == "approved"
    assert app_body["state"] in {"explain", "done"}


def test_fix3_expanded_fixed_risk_rules_even_when_prism_down(tmp_path: Path) -> None:
    from engine.risk import detect_risk_signal

    # Low risk cases
    assert detect_risk_signal("Delete unused CSS") is None
    assert detect_risk_signal("Add a cache to the product list endpoint") is None
    assert detect_risk_signal("Update author bio page") is None

    # High risk cases
    high_risk_texts = [
        "Drop the users table",
        "Update Stripe checkout amount",
        "rm -rf old logs on server",
        "Truncate staging_orders",
        "Reset user password",
        "Fix admin permission check",
        "Process customer refund",
        "Delete user accounts",
        "Delete old files from S3",
        "Delete records from database",
    ]
    for text in high_risk_texts:
        assert detect_risk_signal(text) is not None, f"Expected high risk for: {text}"

    # Verify via HTTP API even when Prism is completely down
    client, _ = _client(tmp_path, kalo_mock=True, kalo_mock_prism_fail=True)
    for text in [
        "Drop the users table",
        "Update Stripe checkout amount",
        "rm -rf old logs on server",
    ]:
        resp = client.post("/tasks", json={"text": text, "hours_left": 144})
        assert resp.status_code == 201
        body = resp.json()
        assert body["high_risk"] is True, f"Expected API high_risk=True for: {text}"
        assert body["mode"] == "direct", f"Expected direct mode for: {text}"


def test_fix4_skill_inflation_capped_per_task_and_times_done_counts_tasks() -> None:
    from engine.skills import Evidence, assess

    one_task_three_rows = [
        Evidence("explain", 0.9, 0, task_id="tsk_1"),
        Evidence("design", 0.9, 0, task_id="tsk_1"),
        Evidence("explain", 0.9, 0, task_id="tsk_1"),
    ]
    single_row = [Evidence("explain", 0.9, 0, task_id="tsk_1")]
    res_many = assess(one_task_three_rows)
    res_one = assess(single_row)
    assert res_many["times_done"] == 1
    assert res_many["confidence"] == res_one["confidence"]
    assert res_many["confidence"] == 0.2

    two_tasks = one_task_three_rows + [Evidence("explain", 0.9, 0, task_id="tsk_2")]
    res_two = assess(two_tasks)
    assert res_two["times_done"] == 2
    assert res_two["confidence"] > res_many["confidence"]


def test_fix5_assist_option_adds_no_evidence_without_reason_and_scores_only_reason(
    tmp_path: Path,
) -> None:
    client, fastapi_app = _client(tmp_path)
    assert client.post("/profile", json={"id": "beginner"}).status_code == 200
    store = fastapi_app.state.store

    # Task 1: pick suggested option with NO reason -> 0 new evidence rows
    t1 = client.post(
        "/tasks",
        json={"text": "Add input validation to the REST API endpoint", "hours_left": 144},
    ).json()
    assert t1["mode"] == "assist"
    uid = client.cookies.get("kalo_uid")
    before_rows = len(store.get_evidence_rows(uid, "rest_api"))
    s1 = client.post(f"/tasks/{t1['id']}/start").json()
    assert s1["state"] == "collecting"

    score_spy = AsyncMock(return_value=0.77)
    with patch("sarvam.prism.score_answer", new=score_spy):
        r1 = client.post(
            f"/tasks/{t1['id']}/answer",
            json={"selected_option": "Use Pydantic request models", "reason": ""},
        )
    import time
    assert r1.status_code == 200
    r1_body = r1.json()
    for _ in range(100):
        if r1_body["state"] != "running":
            break
        time.sleep(0.02)
        r1_body = client.get(f"/tasks/{t1['id']}").json()
    assert r1_body["state"] == "explain"
    assert score_spy.call_count == 0
    assert len(store.get_evidence_rows(uid, "rest_api")) == before_rows

    # Task 2: pick suggested option WITH own reason -> scores ONLY reason, adds 1 evidence row
    t2 = client.post(
        "/tasks",
        json={"text": "Add pagination to the REST API endpoint", "hours_left": 144},
    ).json()
    assert t2["mode"] == "assist"
    s2 = client.post(f"/tasks/{t2['id']}/start").json()
    assert s2["state"] == "collecting"
    user_reason = "Pydantic catches malformed types before hitting the handler."
    with patch("sarvam.prism.score_answer", new=score_spy):
        r2 = client.post(
            f"/tasks/{t2['id']}/answer",
            json={"selected_option": "Use Pydantic request models", "reason": user_reason},
        )
    assert r2.status_code == 200
    assert score_spy.call_count == 1
    assert score_spy.call_args.args[2] == user_reason
    assert len(store.get_evidence_rows(uid, "rest_api")) == before_rows + 1


def test_fix6_stuck_running_demo_task_times_out_on_read_and_startup(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    client, fastapi_app = _client(tmp_path, db_name="stuck.db")
    store = fastapi_app.state.store
    uid = client.post("/profile", json={"id": "beginner"}).cookies.get("kalo_uid")
    stale_ts = (datetime.now(timezone.utc) - timedelta(minutes=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh_ts = (datetime.now(timezone.utc) - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Stale task times out on GET read and can be retried
    stale = store.create_task(
        {
            "id": "tsk_stale_read",
            "user_id": uid,
            "text": "Add a cache to the product list endpoint",
            "state": "running",
            "skill": "caching",
            "tag_probability": 0.91,
            "hours_left": 1.0,
            "high_risk": False,
            "mode": "direct",
            "rule": "urgent",
            "reason": "It's due in 1 hour, so I'll do it.",
            "runner": "demo",
        }
    )
    conn = store._connect()
    try:
        conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (stale_ts, stale["id"]))
        conn.commit()
    finally:
        conn.close()

    got = client.get(f"/tasks/{stale['id']}")
    assert got.status_code == 200
    assert got.json()["state"] == "failed"
    assert "timed out" in (got.json()["error"] or "").lower()

    # Fresh running task is untouched
    fresh = store.create_task(
        {
            "id": "tsk_fresh_run",
            "user_id": uid,
            "text": "Add a cache to the product list endpoint",
            "state": "running",
            "skill": "caching",
            "tag_probability": 0.91,
            "hours_left": 1.0,
            "high_risk": False,
            "mode": "direct",
            "rule": "urgent",
            "reason": "It's due in 1 hour, so I'll do it.",
            "runner": "demo",
        }
    )
    conn = store._connect()
    try:
        conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (fresh_ts, fresh["id"]))
        conn.commit()
    finally:
        conn.close()
    assert client.get(f"/tasks/{fresh['id']}").json()["state"] == "running"

    # Stale task swept on startup of a new app instance
    stale_boot = store.create_task(
        {
            "id": "tsk_stale_boot",
            "user_id": uid,
            "text": "Add a cache to the product list endpoint",
            "state": "running",
            "skill": "caching",
            "tag_probability": 0.91,
            "hours_left": 1.0,
            "high_risk": False,
            "mode": "direct",
            "rule": "urgent",
            "reason": "It's due in 1 hour, so I'll do it.",
            "runner": "demo",
        }
    )
    conn = store._connect()
    try:
        conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (stale_ts, stale_boot["id"]))
        conn.commit()
    finally:
        conn.close()

    _client2, app2 = _client(tmp_path, db_name="stuck.db")
    boot_row = app2.state.store.get_task(uid, stale_boot["id"])
    assert boot_row["state"] == "failed"
    assert "timed out" in (boot_row["error"] or "").lower()
    assert app2.state.store.get_task(uid, fresh["id"])["state"] == "running"


def test_fix7_skills_has_evidence_and_ui_copy(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    assert client.post("/profile", json={"id": "beginner"}).status_code == 200
    skills_resp = client.get("/skills")
    assert skills_resp.status_code == 200
    by_skill = {s["skill"]: s for s in skills_resp.json()["skills"]}
    assert by_skill["caching"]["has_evidence"] is True
    assert by_skill["sql"]["has_evidence"] is False

    app_js = (Path(__file__).resolve().parent.parent / "web" / "app.js").read_text(encoding="utf-8")
    assert "Not rated yet" in app_js
    assert "unused-skills-group" in app_js
    assert "confidenceBand" in app_js
    assert '"rule: "' not in app_js


def test_fix8_public_rate_limits_security_headers_secure_cookie_and_nan_deadlines(
    tmp_path: Path,
) -> None:
    client, _ = _client(tmp_path, db_name="public_sec.db", kalo_public=True)

    # Security headers on every response
    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert health.headers.get("x-frame-options") == "DENY"
    assert health.headers.get("referrer-policy")
    assert health.headers.get("permissions-policy")
    assert health.headers.get("content-security-policy")

    # Secure cookie when behind HTTPS proxy
    https_client, _ = _client(tmp_path, db_name="public_https.db", kalo_public=True)
    r_https = https_client.get("/health", headers={"X-Forwarded-Proto": "https"})
    set_cookie = r_https.headers.get("set-cookie", "").lower()
    assert "kalo_uid=" in set_cookie
    assert "secure" in set_cookie
    assert "httponly" in set_cookie

    # Reject NaN, Infinity, and negative deadlines on /tasks, /preview, /deadline
    nan_resp = client.post(
        "/tasks",
        content='{"text": "Add a cache", "hours_left": NaN}',
        headers={"Content-Type": "application/json"},
    )
    assert nan_resp.status_code in (400, 422)
    inf_resp = client.post(
        "/tasks",
        content='{"text": "Add a cache", "hours_left": Infinity}',
        headers={"Content-Type": "application/json"},
    )
    assert inf_resp.status_code in (400, 422)
    neg_resp = client.post("/tasks", json={"text": "Add a cache", "hours_left": -2})
    assert neg_resp.status_code in (400, 422)

    valid_task = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144},
    )
    assert valid_task.status_code == 201
    tid = valid_task.json()["id"]
    for ep in (f"/tasks/{tid}/preview", f"/tasks/{tid}/deadline"):
        r_nan = client.post(
            ep,
            content='{"hours_left": NaN}',
            headers={"Content-Type": "application/json"},
        )
        assert r_nan.status_code in (400, 422)
        r_neg = client.post(ep, json={"hours_left": -1})
        assert r_neg.status_code in (400, 422)

    # Public mode rate limits /speech and /docs
    for _ in range(app_module.PUBLIC_DOCS_USER_LIMIT):
        r_doc = client.post("/docs/parse", files={"file": ("a.png", b"png", "image/png")})
        assert r_doc.status_code == 200
    r_doc_blocked = client.post("/docs/parse", files={"file": ("a.png", b"png", "image/png")})
    assert r_doc_blocked.status_code == 429
    assert r_doc_blocked.json()["code"] == "rate_limited"

    for _ in range(app_module.PUBLIC_SPEECH_USER_LIMIT):
        r_tts = client.post("/speech/speak", json={"text": "hi", "language_code": "en-IN"})
        assert r_tts.status_code in (200, 503)
    r_tts_blocked = client.post("/speech/speak", json={"text": "hi", "language_code": "en-IN"})
    assert r_tts_blocked.status_code == 429
    assert r_tts_blocked.json()["code"] == "rate_limited"


def test_step2_typed_assist_answer_matching_option_adds_no_evidence(tmp_path: Path) -> None:
    client, fastapi_app = _client(tmp_path)
    assert client.post("/profile", json={"id": "beginner"}).status_code == 200
    store = fastapi_app.state.store

    t = client.post(
        "/tasks",
        json={"text": "Add input validation to the REST API endpoint", "hours_left": 144},
    ).json()
    assert t["mode"] == "assist"
    uid = client.cookies.get("kalo_uid")
    before_rows = len(store.get_evidence_rows(uid, "rest_api"))
    started = client.post(f"/tasks/{t['id']}/start").json()
    assert started["state"] == "collecting"
    suggested = started["prompt"]["options"][0]

    score_spy = AsyncMock(return_value=0.9)
    with patch("sarvam.prism.score_answer", new=score_spy):
        resp = client.post(
            f"/tasks/{t['id']}/answer",
            json={"text": f"  {suggested.upper()}  ", "skip": False},
        )
    assert resp.status_code == 200
    import time
    body = resp.json()
    for _ in range(100):
        if body["state"] != "running":
            break
        time.sleep(0.02)
        body = client.get(f"/tasks/{t['id']}").json()
    assert body["state"] == "explain"
    assert score_spy.call_count == 0
    assert len(store.get_evidence_rows(uid, "rest_api")) == before_rows




