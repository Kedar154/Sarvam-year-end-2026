"""HTTP API tests for Kalo FastAPI app."""
from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import create_app
from config import Settings
from sarvam.prism import TagRiskResult


def _make_app(tmp_path: Path, **overrides):
    defaults = dict(
        kalo_db=str(tmp_path / "api_test.db"),
        runner="demo",
        kalo_mock=True,
        kalo_public=False,
        sarvam_api_key="sk_never_expose_me",
        loka_token="loka_never_expose_me",
    )
    defaults.update(overrides)
    return create_app(Settings(**defaults))


def _mock_tag(skill: str = "caching", prob: float = 0.91, ok: bool = True) -> TagRiskResult:
    return TagRiskResult(
        skill=skill,
        tag_probability=prob if ok else 0.0,
        top_skills=[(skill, prob), ("rest_api", 0.06), ("sql", 0.03)] if ok else [],
        harm_probability=0.12 if ok else None,
        prism_high_risk=False,
        ok=ok,
        error=None if ok else "mock_prism_down",
    )


def test_health_cookie_and_no_secrets(tmp_path):
    client = TestClient(_make_app(tmp_path))
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {
        "ok": True,
        "sarvam_key_set": True,
        "loka_token_set": True,
        "runner": "demo",
        "runner_status": "ready",
        "public_mode": False,
        "mock": True,
    }
    assert "sk_never_expose_me" not in resp.text
    assert "loka_never_expose_me" not in resp.text

    set_cookie = resp.headers.get("set-cookie", "")
    assert "kalo_uid=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()


def test_full_api_lifecycle_and_cross_user_isolation(tmp_path):
    app = _make_app(tmp_path)
    user_a = TestClient(app)
    user_b = TestClient(app)

    prof = user_a.post("/profile", json={"id": "beginner"})
    assert prof.status_code == 200
    assert prof.json()["profile"] == "beginner"
    assert len(prof.json()["skills"]) == 16

    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91))):
        created = user_a.post("/tasks", json={"text": "Add a cache to product list", "hours_left": 144, "high_risk": False})
    assert created.status_code == 201
    task = created.json()
    task_id = task["id"]
    assert task["mode"] == "lead"
    assert task["rule"] == "learn"
    assert task["mock"] is True

    # Preview does not mutate stored task
    preview = user_a.post(f"/tasks/{task_id}/preview", json={"hours_left": 1})
    assert preview.status_code == 200
    assert preview.json()["outcome"] == "direct"
    assert user_a.get(f"/tasks/{task_id}").json()["hours_left"] == 144.0

    # Cross-user isolation
    assert user_b.get(f"/tasks/{task_id}").status_code == 404
    assert user_b.post(f"/tasks/{task_id}/start").status_code == 404

    # Toggle keep on skills endpoint
    patched = user_a.patch("/skills/caching", json={"keep": False})
    assert patched.status_code == 200
    assert patched.json()["keep"] is False
    skills = user_a.get("/skills").json()["skills"]
    assert {s["skill"]: s["keep"] for s in skills}["caching"] is False


def test_dictation_speech_docs_and_upload_limits(tmp_path):
    client = TestClient(_make_app(tmp_path))

    assert client.get("/dictation").json() == {"wispr": True}

    bad = client.post("/dictation/transcribe", json={"audio": "not-valid-base64!!!"})
    assert bad.status_code == 400
    assert "error" in bad.json()

    fake_stt = type("FakeSTT", (), {"text": "hello world", "language_code": "en-IN", "ok": True, "error": None, "mock": True})()
    wav_b64 = base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt ").decode("ascii")
    with patch("sarvam.speech.transcribe_audio", new=AsyncMock(return_value=fake_stt)):
        ok = client.post("/dictation/transcribe", json={"audio": wav_b64})
    assert ok.status_code == 200
    assert ok.json() == {"text": "hello world", "mock": True}

    with patch("sarvam.speech.transcribe_audio", new=AsyncMock(return_value=fake_stt)):
        stt = client.post("/speech/transcribe", files={"file": ("a.webm", b"audio", "audio/webm")})
    assert stt.status_code == 200
    assert stt.json()["text"] == "hello world"

    # TTS ok + unavailable (503)
    fake_tts_ok = type("FakeTTS", (), {"audio_bytes": b"ID3fake", "content_type": "audio/mpeg", "ok": True, "error": None, "mock": True})()
    with patch("sarvam.speech.speak_text", new=AsyncMock(return_value=fake_tts_ok)):
        tts = client.post("/speech/speak", json={"text": "Hello"})
    assert tts.status_code == 200
    assert tts.headers["content-type"].startswith("audio/mpeg")
    assert tts.content == b"ID3fake"

    fake_tts_fail = type("FakeTTS", (), {"audio_bytes": None, "content_type": "audio/mpeg", "ok": False, "error": "down", "mock": True})()
    with patch("sarvam.speech.speak_text", new=AsyncMock(return_value=fake_tts_fail)):
        tts_fail = client.post("/speech/speak", json={"text": "Hello"})
    assert tts_fail.status_code == 503
    assert tts_fail.json()["code"] == "speech_unavailable"

    # Docs parse + 10 MB cap
    fake_doc = type("FakeDoc", (), {"text": "Cache diagram", "thin": False, "ok": True, "error": None, "mock": True})()
    with patch("sarvam.docs.parse_document", new=AsyncMock(return_value=fake_doc)):
        doc = client.post("/docs/parse", files={"file": ("note.png", b"pngbytes", "image/png")})
    assert doc.status_code == 200
    assert doc.json()["text"] == "Cache diagram"

    oversized = b"x" * (10 * 1024 * 1024 + 1)
    too_big = client.post("/docs/parse", files={"file": ("big.png", oversized, "image/png")})
    assert too_big.status_code == 413
    assert too_big.json()["code"] == "payload_too_large"


def test_public_mode_limits(tmp_path):
    app = _make_app(tmp_path, kalo_public=True, runner="demo")
    client = TestClient(app)

    # > 500 char task text rejected with 400
    long_resp = client.post("/tasks", json={"text": "a" * 501, "hours_left": 10})
    assert long_resp.status_code == 400
    assert long_resp.json()["code"] == "bad_request"

    # 20 tasks/user/day allowed, 21st returns 429
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91))):
        for i in range(20):
            r = client.post("/tasks", json={"text": f"Task {i}", "hours_left": 10})
            assert r.status_code == 201
        r21 = client.post("/tasks", json={"text": "Task 21", "hours_left": 10})
    assert r21.status_code == 429
    assert r21.json()["code"] == "rate_limited"


def test_demo_beginner_cache_deadlines_and_no_answer_leak(tmp_path, monkeypatch):
    monkeypatch.setenv("KALO_MOCK", "1")
    app = _make_app(tmp_path, runner="demo")
    client = TestClient(app)

    prof = client.post("/profile", json={"id": "beginner"})
    assert prof.status_code == 200

    # 1h -> direct, 24h -> assist (new skill + short time reason), 144h -> lead
    r_1h = client.post("/tasks", json={"text": "Add a cache to the product list endpoint", "hours_left": 1})
    assert r_1h.status_code == 201
    t_1h = r_1h.json()
    assert t_1h["skill"] == "caching"
    assert t_1h["high_risk"] is False
    assert t_1h["mode"] == "direct"
    assert t_1h["rule"] == "urgent"
    assert "expected_key_point" not in r_1h.text

    r_24h = client.post("/tasks", json={"text": "Add a cache to the product list endpoint", "hours_left": 24})
    assert r_24h.status_code == 201
    t_24h = r_24h.json()
    assert t_24h["skill"] == "caching"
    assert t_24h["high_risk"] is False
    assert t_24h["mode"] == "assist"
    assert t_24h["rule"] == "practise"
    assert t_24h["reason"] == "Caching is new to you, but you only have 24 hours. You make the key decision and I'll do the rest."
    assert "expected_key_point" not in r_24h.text

    r_144h = client.post("/tasks", json={"text": "Add a cache to the product list endpoint", "hours_left": 144})
    assert r_144h.status_code == 201
    t_144h = r_144h.json()
    assert t_144h["skill"] == "caching"
    assert t_144h["high_risk"] is False
    assert t_144h["mode"] == "lead"
    assert t_144h["rule"] == "learn"
    assert "expected_key_point" not in r_144h.text

    # Preview matches 1h, 24h, and 144h without persisting
    p_1h = client.post(f"/tasks/{t_144h['id']}/preview", json={"hours_left": 1}).json()
    p_24h = client.post(f"/tasks/{t_144h['id']}/preview", json={"hours_left": 24}).json()
    p_144h = client.post(f"/tasks/{t_144h['id']}/preview", json={"hours_left": 144}).json()
    assert p_1h["mode"] == "direct"
    assert p_24h["mode"] == "assist"
    assert "Caching is new to you, but you only have 24 hours." in p_24h["reason"]
    assert p_144h["mode"] == "lead"

    # Never leak expected_key_point across needs_level, collecting (assist/lead), or explain
    r_sql = client.post("/tasks", json={"text": "Optimize this SQL query", "hours_left": 144})
    t_sql = r_sql.json()
    assert t_sql["state"] == "needs_level"
    assert "expected_key_point" not in r_sql.text
    r_rated = client.post(f"/tasks/{t_sql['id']}/rating", json={"level": 1})
    assert "expected_key_point" not in r_rated.text
    assert r_rated.json()["prompt"]["kind"] == "level"

    r_assist_start = client.post(f"/tasks/{t_24h['id']}/start")
    assert r_assist_start.json()["state"] == "collecting"
    assert "expected_key_point" not in r_assist_start.text

    r_lead_start = client.post(f"/tasks/{t_144h['id']}/start")
    assert r_lead_start.json()["state"] == "collecting"
    assert "expected_key_point" not in r_lead_start.text

    r_explain = client.post(
        f"/tasks/{t_1h['id']}/start",
    )
    import time
    for _ in range(100):
        if r_explain.json()["state"] != "running":
            break
        time.sleep(0.02)
        r_explain = client.get(f"/tasks/{t_1h['id']}")
    assert r_explain.json()["state"] == "explain"
    assert "expected_key_point" not in r_explain.text
    assert "expected_key_point" not in client.get(f"/tasks/{t_1h['id']}").text
