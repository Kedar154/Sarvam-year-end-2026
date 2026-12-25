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

    started = client.post(f"/tasks/{task['id']}/start")
    assert started.status_code == 200
    assert started.json()["state"] == "explain"
    assert started.json()["result"] is not None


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

    started = client.post(f"/tasks/{task['id']}/start")
    assert started.status_code == 200
    waiting = started.json()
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
    assert w2["state"] == "awaiting_approval"
    approved = client.post(f"/tasks/{t2['id']}/approve", json={"approved": True})
    assert approved.status_code == 200
    app_body = approved.json()
    assert app_body["approval_status"] == "approved"
    assert app_body["state"] in {"explain", "done"}
