"""Failure-handling tests covering every row of handoff section 11."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine.store import Store


def _build_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    db_name: str = "test_failures.db",
    extra_env: dict[str, str] | None = None,
) -> tuple[TestClient, Any, Path]:
    db_path = tmp_path / db_name
    env = {
        "KALO_DB": str(db_path),
        "KALO_MOCK": "1",
        "KALO_MOCK_PRISM_FAIL": "0",
        "KALO_PUBLIC": "0",
        "RUNNER": "demo",
        "SARVAM_API_KEY": "",
        "LOKA_TOKEN": "",
    }
    if extra_env:
        env.update(extra_env)
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    import app as app_module

    fastapi_app = app_module.create_app()
    client = TestClient(fastapi_app)
    return client, app_module, db_path


def _cookie_uid(client: TestClient) -> str:
    uid = client.cookies.get("kalo_uid")
    assert uid, "Expected kalo_uid cookie to be issued"
    return uid


def _no_zero_score_evidence(db_path: Path, user_id: str) -> None:
    store = Store(db_path)
    rows = store.get_evidence_rows(user_id)
    for row in rows:
        assert row["result"] != 0.0, f"Unexpected 0.0 score evidence stored: {row}"


def test_prism_down_allows_skill_pick_keeps_fixed_risk_and_never_scores_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app, db_path = _build_client(
        tmp_path,
        monkeypatch,
        extra_env={"KALO_MOCK_PRISM_FAIL": "1"},
    )
    # 1. Fixed risk signal still marks high risk even with Prism down.
    risky_resp = client.post(
        "/tasks",
        json={"text": "Update payments/refund.py webhook handler", "hours_left": 144, "high_risk": False},
    )
    assert risky_resp.status_code in (200, 201)
    risky = risky_resp.json()
    assert risky["high_risk"] is True
    assert risky["mode"] == "direct"

    # 2. User toggle still marks high risk even with Prism down.
    toggled_resp = client.post(
        "/tasks",
        json={"text": "Adjust button spacing", "hours_left": 144, "high_risk": True},
    )
    assert toggled_resp.status_code in (200, 201)
    assert toggled_resp.json()["high_risk"] is True
    assert toggled_resp.json()["mode"] == "direct"

    # 3. Low-risk task when Prism is down lets user pick the skill and saves open answer unscored.
    resp = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144, "high_risk": False},
    )
    assert resp.status_code in (200, 201)
    task = resp.json()
    uid = _cookie_uid(client)
    assert task["state"] == "needs_skill"

    pick = client.post(f"/tasks/{task['id']}/skill", json={"skill": "caching"})
    assert pick.status_code == 200
    task = pick.json()

    if task["state"] == "needs_level" and task.get("needs_self_rating"):
        rated = client.post(f"/tasks/{task['id']}/rating", json={"level": 1})
        assert rated.status_code == 200
        task = rated.json()

    assert task["state"] == "needs_level"
    answer_text = "I would invalidate the cache entry whenever the product price updates."
    ans = client.post(f"/tasks/{task['id']}/answer", json={"text": answer_text})
    assert ans.status_code == 200
    task = ans.json()

    # Open answer was saved in dialogue, with score=None, and NO 0.0 evidence was added.
    user_entries = [d for d in task.get("dialogue", []) if d.get("role") == "user"]
    assert any(answer_text in (d.get("text") or "") for d in user_entries)
    assert all(d.get("score") is None for d in user_entries)

    store = Store(db_path)
    explain_rows = [r for r in store.get_evidence_rows(uid, "caching") if r["kind"] in ("explain", "design")]
    assert explain_rows == [], "Failed Prism scoring must not add evidence"
    _no_zero_score_evidence(db_path, uid)


def test_coach_105b_down_falls_back_to_template_question(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sarvam.chat as sarvam_chat

    # With no SARVAM_API_KEY and KALO_MOCK=0, chat module must fail soft and return template fallback.
    client, _app, db_path = _build_client(
        tmp_path,
        monkeypatch,
        extra_env={"KALO_MOCK": "0", "SARVAM_API_KEY": ""},
    )
    # Seed beginner profile so caching needs no self-rating and goes straight to ask_level or lead.
    client.post("/profile", json={"id": "beginner"})

    # Directly verify fallback on generate_level_question and generate_assist_question.
    import asyncio
    import config

    cfg = config.get_settings()
    q_level = asyncio.run(sarvam_chat.generate_level_question("caching", "Add cache", settings=cfg))
    assert q_level.question.strip()
    assert q_level.fallback is True

    q_assist = asyncio.run(sarvam_chat.generate_assist_question("caching", "Add cache", settings=cfg))
    assert q_assist.question.strip()
    assert q_assist.fallback is True

    # Also verify bad JSON in coach response produces template fallback cleanly.
    import httpx

    async def _bad_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "{not valid json"}}]})

    async def _run_bad_json() -> Any:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_bad_json_handler)) as hc:
            bad_cfg = config.Settings(sarvam_api_key="test-key-not-real")
            return await sarvam_chat.generate_level_question(
                "caching",
                "Add cache to list endpoint",
                settings=bad_cfg,
                client=hc,
            )

    q_bad = asyncio.run(_run_bad_json())
    assert q_bad.question.strip()
    assert q_bad.fallback is True

    # Text task flow stays usable.
    resp = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144, "high_risk": False},
    )
    assert resp.status_code in (200, 201)
    assert resp.json()["state"] in ("needs_skill", "needs_level", "decided")
    _no_zero_score_evidence(db_path, _cookie_uid(client))


def test_saaras_and_bulbul_down_leave_text_flow_usable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sarvam.speech as sarvam_speech

    async def _mock_transcribe_fail(*args: Any, **kwargs: Any) -> sarvam_speech.TranscribeResult:
        return sarvam_speech.TranscribeResult(text="", language_code=None, ok=False, error="saaras_down", mock=False)

    async def _mock_speak_fail(*args: Any, **kwargs: Any) -> sarvam_speech.SpeakResult:
        return sarvam_speech.SpeakResult(audio_bytes=None, ok=False, error="bulbul_down", mock=False)

    monkeypatch.setattr(sarvam_speech, "transcribe_audio", _mock_transcribe_fail)
    monkeypatch.setattr(sarvam_speech, "speak_text", _mock_speak_fail)

    client, _app, _db_path = _build_client(tmp_path, monkeypatch)

    stt = client.post(
        "/speech/transcribe",
        files={"file": ("clip.webm", b"fake-audio-bytes", "audio/webm")},
        data={"mode": "transcribe"},
    )
    assert stt.status_code == 200
    stt_body = stt.json()
    assert stt_body["ok"] is False

    tts = client.post("/speech/speak", json={"text": "Hello learner", "language_code": "en-IN"})
    assert tts.status_code == 503
    tts_body = tts.json()
    assert "error" in tts_body

    # Text flow still works end to end.
    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 1, "high_risk": False},
    )
    assert created.status_code in (200, 201)
    assert created.json()["mode"] == "direct"


def test_document_ai_down_returns_ok_false_and_prompts_typing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sarvam.docs as sarvam_docs

    async def _mock_parse_fail(*args: Any, **kwargs: Any) -> sarvam_docs.DocParseResult:
        return sarvam_docs.DocParseResult(text="", thin=False, ok=False, error="doc_ai_timeout", mock=False)

    monkeypatch.setattr(sarvam_docs, "parse_document", _mock_parse_fail)

    client, _app, _db_path = _build_client(tmp_path, monkeypatch)
    resp = client.post(
        "/docs/parse",
        files={"file": ("sketch.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body.get("error")


def test_coding_model_down_retries_with_fallback_then_fails_soft_and_allows_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import httpx
    import config
    import sarvam.chat as sarvam_chat

    # 1. Verify sarvam.chat.generate_code_preview tries primary model, falls back to DeepSeek once, then returns ok=False.
    called_models: list[str] = []

    async def _always_500(request: httpx.Request) -> httpx.Response:
        import json

        payload = json.loads(request.content.decode("utf-8"))
        called_models.append(payload.get("model", ""))
        return httpx.Response(500, json={"error": "model_down"})

    async def _run_preview() -> Any:
        cfg = config.Settings(
            sarvam_api_key="test-key-not-real",
            coding_model="deepseekv4.1-flash-1017",
            coding_model_final="glm5.3",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(_always_500)) as hc:
            return await sarvam_chat.generate_code_preview(
                "Add a cache",
                "Build a simple TTL cache.",
                settings=cfg,
                client=hc,
            )

    failed_preview = asyncio.run(_run_preview())
    assert failed_preview.ok is False
    assert len(called_models) >= 2

    # 2. Verify task transitions to failed when DemoRunner fails, and retry succeeds.
    attempts = {"count": 0}

    async def _flaky_code_preview(task_text: str, brief: str, **kwargs: Any) -> sarvam_chat.CodePreview:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return sarvam_chat.CodePreview(
                filename="",
                code="",
                explanation="",
                model="deepseekv4.1-flash-1017",
                ok=False,
                error="coding_model_down",
                mock=True,
            )
        return sarvam_chat.CodePreview(
            filename="cache.py",
            code="CACHE = {}\n",
            explanation="Simple in-memory cache preview.",
            model="mock-deepseekv4.1-flash-1017",
            ok=True,
            error=None,
            mock=True,
        )

    monkeypatch.setattr(sarvam_chat, "generate_code_preview", _flaky_code_preview)

    client, _app, _db_path = _build_client(tmp_path, monkeypatch)
    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 1, "high_risk": False},
    )
    assert created.status_code in (200, 201)
    task = created.json()

    first_start = client.post(f"/tasks/{task['id']}/start")
    assert first_start.status_code == 200
    import time
    first_body = first_start.json()
    for _ in range(100):
        if first_body["state"] != "running":
            break
        time.sleep(0.02)
        first_body = client.get(f"/tasks/{task['id']}").json()
    assert first_body["state"] == "failed"
    assert first_body.get("error")

    retry = client.post(f"/tasks/{task['id']}/start")
    assert retry.status_code == 200
    retry_body = retry.json()
    for _ in range(100):
        if retry_body["state"] != "running":
            break
        time.sleep(0.02)
        retry_body = client.get(f"/tasks/{task['id']}").json()
    assert retry_body["state"] in ("explain", "done")
    assert retry_body["result"] is not None
    assert attempts["count"] == 2


def test_loka_runner_unreachable_keeps_task_ready_and_allows_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app, _db_path = _build_client(
        tmp_path,
        monkeypatch,
        extra_env={"RUNNER": "loka"},
    )
    health = client.get("/health").json()
    assert health["runner"] == "loka"
    assert health["runner_status"] == "not_connected"

    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 1, "high_risk": False},
    )
    assert created.status_code in (200, 201)
    task = created.json()

    start1 = client.post(f"/tasks/{task['id']}/start")
    assert start1.status_code == 200
    body1 = start1.json()
    assert body1["state"] == "ready"
    assert body1["runner_status"] == "not_connected"
    assert body1.get("error") and "loka" in body1["error"].lower()

    # Retrying stays safe and reports the same clear error.
    start2 = client.post(f"/tasks/{task['id']}/start")
    assert start2.status_code == 200
    body2 = start2.json()
    assert body2["state"] == "ready"
    assert body2["runner_status"] == "not_connected"


def test_quest_failure_shows_error_and_allows_retry_or_direct_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sarvam.chat as sarvam_chat

    calls = {"n": 0}

    async def _fail_then_ok(task_text: str, brief: str, **kwargs: Any) -> sarvam_chat.CodePreview:
        calls["n"] += 1
        if calls["n"] == 1:
            return sarvam_chat.CodePreview(
                filename="",
                code="",
                explanation="",
                model="mock-deepseekv4.1-flash-1017",
                ok=False,
                error="Runner quest crashed",
                mock=True,
            )
        return sarvam_chat.CodePreview(
            filename="cache.py",
            code="def get_cached(): return None\n",
            explanation="Mock fallback preview.",
            model="mock-deepseekv4.1-flash-1017",
            ok=True,
            error=None,
            mock=True,
        )

    monkeypatch.setattr(sarvam_chat, "generate_code_preview", _fail_then_ok)

    client, _app, _db_path = _build_client(tmp_path, monkeypatch)
    client.post("/profile", json={"id": "beginner"})

    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144, "high_risk": False},
    )
    task = created.json()
    assert task["mode"] == "lead"

    # Switch to direct and start -> fails first time.
    switched = client.post(f"/tasks/{task['id']}/mode", json={"mode": "direct", "just_do_it": True})
    assert switched.status_code == 200
    assert switched.json()["mode"] == "direct"

    import time
    failed = client.post(f"/tasks/{task['id']}/start").json()
    for _ in range(100):
        if failed["state"] != "running":
            break
        time.sleep(0.02)
        failed = client.get(f"/tasks/{task['id']}").json()
    assert failed["state"] == "failed"
    assert "crashed" in (failed.get("error") or "").lower()

    # Still allows switching to direct or retrying.
    re_direct = client.post(f"/tasks/{task['id']}/mode", json={"mode": "direct", "just_do_it": True})
    assert re_direct.status_code == 200

    retried = client.post(f"/tasks/{task['id']}/start").json()
    for _ in range(100):
        if retried["state"] != "running":
            break
        time.sleep(0.02)
        retried = client.get(f"/tasks/{task['id']}").json()
    assert retried["state"] in ("explain", "done")
    assert retried["result"] is not None


def test_lead_mode_after_two_hints_allows_fill_gaps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app, _db_path = _build_client(tmp_path, monkeypatch)
    client.post("/profile", json={"id": "beginner"})

    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144, "high_risk": False},
    )
    task = created.json()
    assert task["mode"] == "lead"

    started = client.post(f"/tasks/{task['id']}/start")
    assert started.status_code == 200
    task = started.json()
    assert task["state"] == "collecting"
    assert task["prompt"]["kind"] == "lead"
    assert task["prompt"]["can_fill_gaps"] is False

    # Hint 1: incomplete design (only names a component).
    a1 = client.post(f"/tasks/{task['id']}/answer", json={"text": "Use a Redis cache service."})
    assert a1.status_code == 200
    task = a1.json()
    assert task["state"] == "collecting"
    assert task["hints_used"] == 1
    assert task["prompt"]["can_fill_gaps"] is False

    # Hint 2: still missing items -> can_fill_gaps becomes True.
    a2 = client.post(f"/tasks/{task['id']}/answer", json={"text": "Store product list in the cache layer."})
    assert a2.status_code == 200
    task = a2.json()
    assert task["state"] == "collecting"
    assert task["hints_used"] == 2
    assert task["prompt"]["can_fill_gaps"] is True
    assert task["prompt"]["missing_items"]

    # Fill gaps finishes collecting and moves past collecting.
    filled = client.post(f"/tasks/{task['id']}/answer", json={"text": "", "fill_gaps": True})
    assert filled.status_code == 200
    task = filled.json()
    assert task["state"] in ("ready", "running", "explain", "done")


def test_restart_mid_task_reloads_state_and_dialogue_from_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client1, _app1, db_path = _build_client(tmp_path, monkeypatch, db_name="restart.db")
    client1.post("/profile", json={"id": "beginner"})

    created = client1.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144, "high_risk": False},
    )
    task = created.json()
    uid = _cookie_uid(client1)
    client1.post(f"/tasks/{task['id']}/start")
    after_hint = client1.post(
        f"/tasks/{task['id']}/answer",
        json={"text": "Redis cache service holds the product list."},
    ).json()
    assert after_hint["state"] == "collecting"
    assert after_hint["hints_used"] == 1
    dialogue_before = after_hint["dialogue"]
    assert dialogue_before

    # Simulate process restart with a fresh FastAPI app & TestClient pointing to the same SQLite DB.
    client2, _app2, _db2 = _build_client(tmp_path, monkeypatch, db_name="restart.db")
    client2.cookies.set("kalo_uid", uid)

    reloaded = client2.get(f"/tasks/{task['id']}")
    assert reloaded.status_code == 200
    data = reloaded.json()
    assert data["id"] == task["id"]
    assert data["state"] == "collecting"
    assert data["hints_used"] == 1
    assert data["dialogue"] == dialogue_before
    assert db_path.exists()


def test_double_click_start_runs_runner_only_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sarvam.chat as sarvam_chat

    calls = {"count": 0}

    async def _counting_preview(task_text: str, brief: str, **kwargs: Any) -> sarvam_chat.CodePreview:
        calls["count"] += 1
        return sarvam_chat.CodePreview(
            filename="cache.py",
            code="CACHE = {}\n",
            explanation="Single-run mock preview.",
            model="mock-deepseekv4.1-flash-1017",
            ok=True,
            error=None,
            mock=True,
        )

    monkeypatch.setattr(sarvam_chat, "generate_code_preview", _counting_preview)

    client, _app, _db_path = _build_client(tmp_path, monkeypatch)
    created = client.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 1, "high_risk": False},
    )
    task = created.json()

    import time
    r1 = client.post(f"/tasks/{task['id']}/start")
    r2 = client.post(f"/tasks/{task['id']}/start")
    cur = r1.json()
    for _ in range(100):
        if cur["state"] != "running":
            break
        time.sleep(0.02)
        cur = client.get(f"/tasks/{task['id']}").json()
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert calls["count"] == 1
    assert r1.json()["runner_ref"] == r2.json()["runner_ref"]
