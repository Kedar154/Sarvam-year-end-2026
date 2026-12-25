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
        data = r_ans.json()
        if data["state"] == "running":
            asyncio.run(app.state.flow.drain_background())
            data = client.get(f"/tasks/{task['id']}").json()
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
        data = r_ans.json()
        if data["state"] == "running":
            asyncio.run(app.state.flow.drain_background())
            data = client.get(f"/tasks/{task['id']}").json()
        assert data["state"] == "explain"
        assert data["notice"] == UNSCORED_NOTICE
