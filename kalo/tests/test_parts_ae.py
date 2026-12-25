"""Tests for Parts A through E (notice preservation, async DemoRunner, mic, Ask Kalo, past work)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

import app as app_module
from config import Settings
from flow import UNSCORED_NOTICE
from sarvam import prism as sarvam_prism


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    db_file = overrides.pop("kalo_db", str(tmp_path / "kalo_test.db"))
    defaults: dict[str, Any] = {
        "sarvam_api_key": "",
        "sarvam_base_url": "https://api.sarvam.ai",
        "coding_model": "deepseekv4.1-flash-1017",
        "coding_model_final": "glm5.3",
        "coach_model": "sarvam-105b",
        "runner": "demo",
        "loka_mcp_url": "http://127.0.0.1:8081/mcp",
        "loka_token": "",
        "loka_agent": "",
        "loka_web_url": "http://localhost:3000",
        "kalo_db": db_file,
        "kalo_public": False,
        "kalo_mock": True,
        "port": 8090,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _poll_until_settled(client: TestClient, task: dict[str, Any], timeout_s: float = 5.0) -> dict[str, Any]:
    import time

    deadline = time.monotonic() + timeout_s
    data = task
    while data.get("state") == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
        data = client.get(f"/tasks/{task['id']}").json()
    return data


def _create_assist_task(
    client: TestClient,
    *,
    text: str = "Add a cache to the product list endpoint",
    hours_left: float = 24,
    high_risk: bool = False,
    confirm_high_risk: bool = False,
) -> dict[str, Any]:
    r_prof = client.post("/profile", json={"id": "beginner"})
    assert r_prof.status_code == 200
    r_create = client.post(
        "/tasks",
        json={"text": text, "hours_left": hours_left, "high_risk": high_risk},
    )
    assert r_create.status_code == 201
    task = r_create.json()
    if task["state"] == "needs_skill":
        task = client.post(f"/tasks/{task['id']}/skill", json={"skill": "caching"}).json()
    if high_risk and confirm_high_risk:
        r_mode = client.post(
            f"/tasks/{task['id']}/mode",
            json={"mode": "assist", "confirm_high_risk": True},
        )
        assert r_mode.status_code == 200
        task = r_mode.json()
    assert task["state"] == "decided"
    assert task["mode"] == "assist"
    r_start = client.post(f"/tasks/{task['id']}/start")
    assert r_start.status_code == 200
    started = r_start.json()
    assert started["state"] == "collecting"
    assert started["mode"] == "assist"
    return started


def test_part_a_assist_reason_preserves_loka_down_notice(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, runner="loka", loka_token="", loka_agent="")
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        task = _create_assist_task(client)
        options = task["prompt"]["options"]
        assert options
        r_ans = client.post(
            f"/tasks/{task['id']}/answer",
            json={
                "selected_option": options[0],
                "reason": "Simple TTL cache is easier to reason about and debug first.",
            },
        )
        assert r_ans.status_code == 200
        data = r_ans.json()
        assert data["state"] == "ready"
        assert data["notice"] == "Loka isn't running. Retry when Loka is connected."


def test_part_a_assist_reason_preserves_high_risk_approval_notice(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, runner="demo")
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        task = _create_assist_task(
            client,
            text="Update billing cache invalidation rule",
            hours_left=24,
            high_risk=True,
            confirm_high_risk=True,
        )
        options = task["prompt"]["options"]
        assert options
        r_ans = client.post(
            f"/tasks/{task['id']}/answer",
            json={
                "selected_option": options[0],
                "reason": "We must avoid serving stale billing amounts.",
            },
        )
        assert r_ans.status_code == 200
        data = _poll_until_settled(client, r_ans.json())
        assert data["state"] == "awaiting_approval"
        assert data["notice"] == "Waiting for your approval before finishing."


def test_part_a_assist_reason_sets_unscored_notice_when_runner_leaves_no_notice(
    tmp_path: Path, monkeypatch
) -> None:
    async def _fail_score(*_args: Any, **_kwargs: Any) -> float | None:
        return None

    monkeypatch.setattr(sarvam_prism, "score_answer", _fail_score)
    cfg = _make_settings(tmp_path, runner="demo")
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        task = _create_assist_task(client)
        options = task["prompt"]["options"]
        assert options
        r_ans = client.post(
            f"/tasks/{task['id']}/answer",
            json={
                "selected_option": options[0],
                "reason": "TTL keeps memory bounded cleanly.",
            },
        )
        assert r_ans.status_code == 200
        data = _poll_until_settled(client, r_ans.json())
        assert data["state"] == "explain"
        assert data["notice"] == UNSCORED_NOTICE


def test_part_b_demo_runner_returns_running_immediately_and_completes_via_poll(
    tmp_path: Path, monkeypatch
) -> None:
    import time
    from runners.demo import DemoRunner

    orig_start = DemoRunner.start

    async def _slow_start(self, task: dict[str, Any], brief: str):
        await asyncio.sleep(0.3)
        return await orig_start(self, task, brief)

    monkeypatch.setattr(DemoRunner, "start", _slow_start)
    cfg = _make_settings(tmp_path, runner="demo")
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        r_create = client.post(
            "/tasks",
            json={"text": "Add a cache to the product list endpoint", "hours_left": 1, "high_risk": False},
        )
        assert r_create.status_code == 201
        task = r_create.json()
        t0 = time.monotonic()
        r_start = client.post(f"/tasks/{task['id']}/start")
        elapsed = time.monotonic() - t0
        assert r_start.status_code == 200
        started = r_start.json()
        assert started["state"] == "running"
        assert elapsed < 0.25, f"Expected immediate running response, took {elapsed:.3f}s"

        final = started
        for _ in range(30):
            final = client.get(f"/tasks/{task['id']}").json()
            if final["state"] != "running":
                break
            time.sleep(0.05)
        assert final["state"] == "explain"
        assert final["result"] is not None


def test_part_b_restart_makes_inflight_demo_task_retryable(
    tmp_path: Path, monkeypatch
) -> None:
    from runners.demo import DemoRunner

    db_file = str(tmp_path / "restart_b.db")
    cfg = _make_settings(tmp_path, runner="demo", kalo_db=db_file)
    app1 = app_module.create_app(cfg)
    uid = ""
    task_id = ""
    with TestClient(app1) as client1:
        r_create = client1.post(
            "/tasks",
            json={"text": "Add a cache to the product list endpoint", "hours_left": 1, "high_risk": False},
        )
        assert r_create.status_code == 201
        uid = client1.cookies.get("kalo_uid") or ""
        task_id = r_create.json()["id"]
        # Simulate an in-flight demo task written by app1's boot before process crashed
        app1.state.store.update_task(
            uid,
            task_id,
            {
                "state": "running",
                "runner": "demo",
                "runner_ref": "demo_orphan01",
                "runner_status": "working",
                "boot_id": app1.state.flow.boot_id,
            },
        )

    # New process boot -> immediately marks orphaned demo task failed and retryable
    app2 = app_module.create_app(cfg)
    with TestClient(app2) as client2:
        client2.cookies.set("kalo_uid", uid)
        reloaded = client2.get(f"/tasks/{task_id}").json()
        assert reloaded["state"] == "failed"
        assert "restarted" in (reloaded.get("error") or "").lower()

        retried = client2.post(f"/tasks/{task_id}/start").json()
        assert retried["state"] == "running"
        finished = _poll_until_settled(client2, retried)
        assert finished["state"] == "explain"
        assert finished["result"] is not None


def test_part_b_two_fast_clicks_create_only_one_generation(
    tmp_path: Path, monkeypatch
) -> None:
    import sarvam.chat as sarvam_chat

    calls = {"count": 0}

    async def _slow_counting_preview(task_text: str, brief: str, **kwargs: Any) -> sarvam_chat.CodePreview:
        calls["count"] += 1
        await asyncio.sleep(0.15)
        return sarvam_chat.CodePreview(
            filename="cache.py",
            code="CACHE = {}\n",
            explanation="Single generation.",
            model="mock-deepseekv4.1-flash-1017",
            ok=True,
            error=None,
            mock=True,
        )

    monkeypatch.setattr(sarvam_chat, "generate_code_preview", _slow_counting_preview)
    cfg = _make_settings(tmp_path, runner="demo")
    app = app_module.create_app(cfg)

    async def _run() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        flow = app.state.flow
        created = await flow.create_task("u_fast", "Add a cache to the product list endpoint", hours_left=1.0)
        r1, r2 = await asyncio.gather(
            flow.start_task("u_fast", created["id"]),
            flow.start_task("u_fast", created["id"]),
        )
        await flow.drain_background()
        done = flow.get_task("u_fast", created["id"])
        return r1, r2, done

    r1, r2, done = asyncio.run(_run())
    assert calls["count"] == 1
    assert r1["state"] == "running"
    assert r2["state"] == "running"
    assert done["state"] == "explain"



def test_part_c_dictation_no_key_language_timeout_and_rewrites(tmp_path: Path, monkeypatch) -> None:
    import base64
    from sarvam import speech as sarvam_speech

    wav_b64 = base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt ").decode("ascii")

    # No key + mock off -> wispr: false and 412 error shape matching voice.rs
    cfg_nokey = _make_settings(tmp_path, sarvam_api_key="", kalo_mock=False)
    app_nokey = app_module.create_app(cfg_nokey)
    with TestClient(app_nokey) as client:
        assert client.get("/dictation").json() == {"wispr": False}
        refused = client.post("/dictation/transcribe", json={"audio": wav_b64, "language": "hi"})
        assert refused.status_code == 412
        assert list(refused.json().keys()) == ["error"]

    # Success passes normalized language_code="hi-IN" and returns {"text": ...}
    captured: dict[str, Any] = {}

    async def _fake_stt(*args: Any, **kwargs: Any):
        captured.update(kwargs)
        return sarvam_speech.TranscribeResult(text="कैश जोड़ो", language_code="hi-IN", ok=True, mock=False)

    monkeypatch.setattr(sarvam_speech, "transcribe_audio", _fake_stt)
    cfg_key = _make_settings(tmp_path, sarvam_api_key="test-placeholder", kalo_mock=False)
    app_key = app_module.create_app(cfg_key)
    with TestClient(app_key) as client:
        assert client.get("/dictation").json() == {"wispr": True}
        ok = client.post("/dictation/transcribe", json={"audio": wav_b64, "language": "hi"})
        assert ok.status_code == 200
        assert ok.json() == {"text": "कैश जोड़ो"}
        assert captured.get("language_code") == "hi-IN"

    # Timeout / upstream failure -> 502 {"error": "Could not reach Sarvam Saaras"}
    async def _timeout_stt(*_args: Any, **_kwargs: Any):
        raise TimeoutError("timed out")

    monkeypatch.setattr(sarvam_speech, "transcribe_audio", _timeout_stt)
    with TestClient(app_key) as client:
        err = client.post("/dictation/transcribe", json={"audio": wav_b64, "language": "en"})
        assert err.status_code == 502
        assert list(err.json().keys()) == ["error"]

    # Verify next.config.mjs places dictation rewrites BEFORE /api/:path* with no added comments
    next_cfg = (
        Path(__file__).resolve().parents[2] / "workspace" / "frontend" / "next.config.mjs"
    ).read_text(encoding="utf-8")
    idx_dict = next_cfg.index("/api/world/dictation")
    idx_trans = next_cfg.index("/api/world/dictation/transcribe")
    idx_api = next_cfg.index("/api/:path*")
    assert idx_dict < idx_api and idx_trans < idx_api


def test_part_d_ask_kalo_button_and_hash_fragment_handling() -> None:
    import json
    import subprocess

    chat_path = (
        Path(__file__).resolve().parents[2]
        / "workspace"
        / "frontend"
        / "components"
        / "world"
        / "chat.tsx"
    )
    chat_src = chat_path.read_text(encoding="utf-8")
    assert "Ask Kalo" in chat_src
    assert "/#task=${encodeURIComponent(" in chat_src
    assert "?task=" not in chat_src
    assert "\u2014" not in chat_src

    app_js_path = Path(__file__).resolve().parents[1] / "web" / "app.js"
    app_js = app_js_path.read_text(encoding="utf-8")
    assert "function consumeTaskFragment()" in app_js
    assert "ta.value = decoded;" in app_js
    assert "window.history.replaceState" in app_js
    assert "innerHTML" not in app_js

    # Execute the actual consumeTaskFragment function body inside Node with a minimal DOM shim.
    start = app_js.index("function consumeTaskFragment()")
    end = app_js.index("async function init()", start)
    fn_src = app_js[start:end]

    script = f"""
function runCase(rawHash) {{
  const ta = {{ value: "", innerHTML: "" }};
  const pill = {{ pressed: "true", setAttribute(k, v) {{ if (k === "aria-pressed") this.pressed = v; }} }};
  let replaced = null;
  let switchedTab = null;
  let fetchCalled = false;
  const appState = {{ deadlineHours: 144 }};
  const window = {{
    location: {{ hash: rawHash, pathname: "/", search: "" }},
    history: {{ replaceState(_a, _b, u) {{ replaced = u; window.location.hash = ""; }} }},
  }};
  const document = {{ querySelectorAll() {{ return [pill]; }} }};
  function byId(id) {{ return id === "task-text" ? ta : null; }}
  function switchTab(t) {{ switchedTab = t; }}
  function fetch() {{ fetchCalled = true; throw new Error("fetch must not be called"); }}
  {fn_src}
  const consumed = consumeTaskFragment();
  return {{
    consumed,
    value: ta.value,
    innerHTML: ta.innerHTML,
    replaced,
    hashAfter: window.location.hash,
    deadlineHours: appState.deadlineHours,
    pillPressed: pill.pressed,
    switchedTab,
    fetchCalled,
  }};
}}
const hindi = "कैश जोड़ें & test ?#";
const xss = '<img src=x onerror=alert(1)><script>alert(1)</script>';
console.log(JSON.stringify({{
  hindi: runCase("#task=" + encodeURIComponent(hindi)),
  xss: runCase("#task=" + encodeURIComponent(xss)),
  none: runCase(""),
}}));
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    res = json.loads(proc.stdout)

    assert res["hindi"]["consumed"] is True
    assert res["hindi"]["value"] == "कैश जोड़ें & test ?#"
    assert res["hindi"]["replaced"] == "/"
    assert res["hindi"]["hashAfter"] == ""
    assert res["hindi"]["deadlineHours"] is None
    assert res["hindi"]["pillPressed"] == "false"
    assert res["hindi"]["switchedTab"] == "new"
    assert res["hindi"]["fetchCalled"] is False

    assert res["xss"]["consumed"] is True
    assert res["xss"]["value"] == "<img src=x onerror=alert(1)><script>alert(1)</script>"
    assert res["xss"]["innerHTML"] == ""
    assert res["xss"]["deadlineHours"] is None
    assert res["xss"]["fetchCalled"] is False

    assert res["none"]["consumed"] is False
    assert res["none"]["deadlineHours"] == 144
