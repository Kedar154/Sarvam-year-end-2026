"""Security, isolation, hosted-limit, XSS, secret-leak, and risk-boundary tests."""
from __future__ import annotations

import base64
import importlib
import io
import logging
import re
import sys
import wave
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine.risk import combine_risk, detect_risk_signal

SECRET_CANARY = "kalo-secret-canary-7731"


def _build_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    db_name: str = "test_security.db",
    extra_env: dict[str, str] | None = None,
) -> tuple[TestClient, Any]:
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
    return TestClient(fastapi_app), app_module


def _make_valid_wav_b64() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_cross_user_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _c, app_module = _build_client(tmp_path, monkeypatch)
    fastapi_app = app_module.create_app() if hasattr(app_module, "create_app") else app_module.app

    client_a = TestClient(fastapi_app)
    client_b = TestClient(fastapi_app)

    # Set profile and toggle skill keep for User A.
    prof_a = client_a.post("/profile", json={"id": "beginner"})
    assert prof_a.status_code == 200
    patch_a = client_a.patch("/skills/caching", json={"keep": False})
    assert patch_a.status_code == 200
    assert patch_a.json()["keep"] is False

    # User A creates a task.
    created_a = client_a.post(
        "/tasks",
        json={"text": "Add a cache to the product list endpoint", "hours_left": 144, "high_risk": False},
    )
    assert created_a.status_code in (200, 201)
    task_id = created_a.json()["id"]

    # User B has separate skills/profile (default, keep=True, score=0.0).
    skills_b = client_b.get("/skills")
    assert skills_b.status_code == 200
    skills_b_body = skills_b.json()
    assert skills_b_body["profile"] == "default"
    caching_b = next(s for s in skills_b_body["skills"] if s["skill"] == "caching")
    assert caching_b["keep"] is True
    assert caching_b["score"] == 0.0

    # User B gets 404 on every User A task route.
    assert client_b.get(f"/tasks/{task_id}").status_code == 404
    assert client_b.post(f"/tasks/{task_id}/skill", json={"skill": "sql"}).status_code == 404
    assert client_b.post(f"/tasks/{task_id}/rating", json={"level": 2}).status_code == 404
    assert client_b.post(f"/tasks/{task_id}/answer", json={"text": "hijack"}).status_code == 404
    assert client_b.post(f"/tasks/{task_id}/mode", json={"mode": "direct"}).status_code == 404
    assert client_b.post(f"/tasks/{task_id}/risk", json={"high_risk": False}).status_code == 404
    assert client_b.post(f"/tasks/{task_id}/preview", json={"hours_left": 1}).status_code == 404
    assert client_b.post(f"/tasks/{task_id}/start").status_code == 404


def test_dictation_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _app = _build_client(tmp_path, monkeypatch)

    status = client.get("/dictation")
    assert status.status_code == 200
    assert status.json() == {"wispr": True}

    ok_resp = client.post(
        "/dictation/transcribe",
        json={"audio": _make_valid_wav_b64(), "language": "en-IN", "before": "", "after": ""},
    )
    assert ok_resp.status_code == 200
    ok_body = ok_resp.json()
    assert isinstance(ok_body.get("text"), str)

    bad_resp = client.post(
        "/dictation/transcribe",
        json={"audio": "!!!not-valid-base64!!!", "language": "en-IN"},
    )
    assert bad_resp.status_code != 200
    assert "error" in bad_resp.json()


def test_public_hosted_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _app = _build_client(
        tmp_path,
        monkeypatch,
        extra_env={"KALO_PUBLIC": "1", "RUNNER": "loka"},
    )
    # KALO_PUBLIC=1 forces RUNNER=demo.
    health = client.get("/health").json()
    assert health["public_mode"] is True
    assert health["runner"] == "demo"

    # Task text > 500 chars returns 400.
    too_long = client.post(
        "/tasks",
        json={"text": "a" * 501, "hours_left": 10, "high_risk": False},
    )
    assert too_long.status_code == 400
    assert "error" in too_long.json()

    # Upload > 10 MB returns 413.
    big_bytes = b"x" * (10 * 1024 * 1024 + 1)
    big_upload = client.post(
        "/docs/parse",
        files={"file": ("huge.png", big_bytes, "image/png")},
    )
    assert big_upload.status_code == 413
    assert "error" in big_upload.json()

    # First 20 tasks succeed, 21st returns 429.
    for i in range(20):
        resp = client.post(
            "/tasks",
            json={"text": f"Add cache endpoint task {i}", "hours_left": 10, "high_risk": False},
        )
        assert resp.status_code in (200, 201), f"Task {i + 1} unexpectedly failed: {resp.status_code} {resp.text}"

    twenty_first = client.post(
        "/tasks",
        json={"text": "Add cache endpoint task 21", "hours_left": 10, "high_risk": False},
    )
    assert twenty_first.status_code == 429
    assert "error" in twenty_first.json()


def test_xss_safety_and_web_innerhtml_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _app = _build_client(tmp_path, monkeypatch)
    payload = "<script>alert(1)</script>"

    created = client.post(
        "/tasks",
        json={"text": f"Add cache for {payload}", "hours_left": 1, "high_risk": False},
    )
    assert created.status_code in (200, 201)
    task = created.json()
    assert payload in task["text"]

    # GET / HTML must never echo unescaped user payload.
    index_resp = client.get("/")
    if index_resp.status_code == 200:
        assert payload not in index_resp.text

    # Scan kalo/web/app.js if present for unsafe innerHTML assignments.
    web_js = Path(__file__).resolve().parent.parent / "web" / "app.js"
    if web_js.exists():
        content = web_js.read_text(encoding="utf-8")
        # Allow clearing via innerHTML = "" or innerHTML = '', flag non-empty assignments.
        non_empty_inner_html = [
            (idx + 1, line.strip())
            for idx, line in enumerate(content.splitlines())
            if re.search(r"\.innerHTML\s*=\s*(?!(['\"]\s*['\"]))", line)
            and not line.strip().startswith("//")
        ]
        assert non_empty_inner_html == [], f"Unsafe innerHTML usage found in web/app.js: {non_empty_inner_html}"


def test_secret_canary_never_leaks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client, _app = _build_client(
        tmp_path,
        monkeypatch,
        extra_env={"SARVAM_API_KEY": SECRET_CANARY, "KALO_MOCK": "1"},
    )

    responses = [
        client.get("/health"),
        client.get("/skills"),
        client.post("/tasks", json={"text": "Add a cache to the product list", "hours_left": 1, "high_risk": False}),
        client.get("/tasks/does-not-exist"),
        client.post("/speech/speak", json={"text": "test", "language_code": "en-IN"}),
    ]
    for resp in responses:
        assert SECRET_CANARY not in resp.text

    assert SECRET_CANARY not in caplog.text

    # No file under kalo/web/ may contain the secret canary or key name value.
    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.exists():
        for path in web_dir.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="ignore")
                assert SECRET_CANARY not in text


def test_risk_word_boundaries_and_model_cannot_lower_risk() -> None:
    # "author" must NOT match "auth".
    assert detect_risk_signal("Build an author bio page with portrait") is None
    is_risky, reason = combine_risk(False, "Build an author bio page", prism_high_risk=False)
    assert is_risky is False
    assert reason is None

    # "payments/refund.py" IS high risk, even when model says prism_high_risk=False.
    assert detect_risk_signal("Fix bug in payments/refund.py") == "payment"
    is_risky_pay, reason_pay = combine_risk(False, "Fix bug in payments/refund.py", prism_high_risk=False)
    assert is_risky_pay is True
    assert reason_pay is not None and "payment" in reason_pay.lower()

    # Model prism_high_risk=False cannot lower user_risk=True even if user_lowered=True.
    is_risky_user, _ = combine_risk(True, "Update copy", prism_high_risk=False, user_lowered=True)
    assert is_risky_user is True
