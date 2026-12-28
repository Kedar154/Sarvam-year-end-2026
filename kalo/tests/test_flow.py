"""Tests for config, risk signals, Store, runners, and FlowService state machine."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from config import Settings, get_settings
from engine.risk import combine_risk, detect_risk_signal
from engine.store import Store
from flow import FlowError, FlowService, PRISM_UNAVAILABLE_NOTICE, UNSCORED_NOTICE, format_reason
from runners.base import RunnerResult
from runners.demo import DemoRunner, PREVIEW_LABEL
from runners.mcp import McpRunner, NOT_CONNECTED_ERROR
from sarvam.prism import TagRiskResult


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        kalo_db=str(tmp_path / "test_kalo.db"),
        runner="demo",
        kalo_mock=True,
        kalo_public=False,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _mock_tag(skill: str = "caching", prob: float = 0.91, prism_high_risk: bool = False, ok: bool = True) -> TagRiskResult:
    top = [(skill, prob), ("rest_api", 0.06), ("sql", 0.03)] if ok and skill != "other" else []
    return TagRiskResult(
        skill=skill,
        tag_probability=prob if ok and skill != "other" else 0.0,
        top_skills=top,
        harm_probability=0.78 if prism_high_risk else 0.12,
        prism_high_risk=prism_high_risk,
        ok=ok,
        error=None if ok else "mock_prism_down",
    )


class FakeRunner:
    def __init__(self, *, ok: bool = True, delay: float = 0.0) -> None:
        self.name = "demo"
        self.ok = ok
        self.delay = delay
        self.calls = 0
        self.briefs: list[str] = []

    async def start(self, task, brief):
        self.calls += 1
        self.briefs.append(brief)
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.ok:
            return RunnerResult(
                ok=False,
                runner="demo",
                runner_status="error",
                runner_ref="fake_err",
                error="Runner blew up",
            )
        return RunnerResult(
            ok=True,
            runner="demo",
            runner_status="completed",
            runner_ref=f"fake_{self.calls}",
            result={
                "filename": "product_cache.py",
                "code": "# preview",
                "explanation": "Simple TTL cache.",
                "model": "mock-deepseekv4.1-flash-1017",
                "label": PREVIEW_LABEL,
                "mock": True,
            },
        )

    async def status(self, ref):
        return RunnerResult(ok=self.ok, runner="demo", runner_status="completed" if self.ok else "error", runner_ref=ref)


def test_config_defaults_and_secret_hiding(monkeypatch):
    monkeypatch.delenv("RUNNER", raising=False)
    monkeypatch.delenv("KALO_PUBLIC", raising=False)
    monkeypatch.setenv("KALO_MOCK", "1")
    monkeypatch.setenv("SARVAM_API_KEY", "sk_super_secret_value")
    monkeypatch.setenv("MCP_TOKEN", "mcp_super_secret_value")

    cfg = get_settings(reload_env=False)
    assert cfg.runner == "demo"
    assert cfg.kalo_mock is True
    assert "sk_super_secret_value" not in repr(cfg)
    assert "mcp_super_secret_value" not in repr(cfg)

    status = cfg.public_status()
    assert status["has_sarvam_key"] is True
    assert status["has_mcp_token"] is True
    assert status["mock"] is True
    assert "sk_super_secret_value" not in str(status)
    assert "mcp_super_secret_value" not in str(status)

    monkeypatch.setenv("RUNNER", "mcp")
    monkeypatch.setenv("KALO_PUBLIC", "1")
    public_cfg = get_settings(reload_env=False)
    assert public_cfg.runner == "demo"


def test_risk_signals_and_combine_risk():
    assert detect_risk_signal("Fix bug in payments/refund.py") == "payment"
    assert detect_risk_signal("Update db/migrations/001.sql") == "migration"
    assert detect_risk_signal("Rotate api/secrets.py") == "secret"
    assert detect_risk_signal("Fix auth_service.py token check") == "auth"
    assert detect_risk_signal("Handle billing webhook") == "billing"
    assert detect_risk_signal("Run drop_table cleanup") == "drop table"
    assert detect_risk_signal("Export customer_data to csv") == "customer data"
    assert detect_risk_signal("Deploy to prod") == "prod"
    assert detect_risk_signal("Delete user account data") == "delete data"
    assert detect_risk_signal("Delete unused CSS") is None

    # Must not false-positive on substrings
    assert detect_risk_signal("Show author name on product list") is None
    assert detect_risk_signal("Add cache to product endpoint") is None
    assert detect_risk_signal("Authenticate header format notes") is None

    # combine_risk: models only raise, never lower; user_lowered respected
    assert combine_risk(False, "Add cache to product endpoint", True) == (True, "flagged as risky")
    assert combine_risk(False, "Fix payments/refund.py", False) == (True, "mentions payment")
    assert combine_risk(False, "Fix payments/refund.py", True, user_lowered=True) == (False, None)
    assert combine_risk(True, "Add cache", False, user_lowered=True) == (True, "marked high risk by you")


def test_exact_reason_templates():
    assert format_reason("override", skill="caching", hours_left=10, risk_reason=None, days_since=1) == "You asked me to just do it."
    assert (
        format_reason("high_risk", skill="caching", hours_left=100, risk_reason="mentions payment", days_since=1)
        == "A mistake here is costly (mentions payment), so I'll do it and you approve."
    )
    assert format_reason("urgent", skill="caching", hours_left=1, risk_reason=None, days_since=1) == "It's due in 1 hour, so I'll do it."
    assert format_reason("urgent", skill="caching", hours_left=None, risk_reason=None, days_since=1) == "No deadline is set, so I'll treat it as urgent."
    assert format_reason("not_kept", skill="caching", hours_left=144, risk_reason=None, days_since=1) == "You're not trying to keep Caching."
    assert format_reason("strong", skill="testing", hours_left=144, risk_reason=None, days_since=1) == "You're already strong at Testing."
    assert format_reason("learn", skill="caching", hours_left=144, risk_reason=None, days_since=1) == "Caching is new to you, the risk is low and you have 6 days."
    assert (
        format_reason("practise", skill="rest_api", hours_left=144, risk_reason=None, days_since=1)
        == "You know some REST API. You make the key decisions and I'll do the rest."
    )
    assert format_reason("practise", skill="caching", hours_left=144, risk_reason=None, days_since=40) == "You haven't done Caching yourself in 40 days."
    assert format_reason("skipped_question", skill="sql", hours_left=144, risk_reason=None, days_since=None) == "You skipped the check, so I'll do it."
    assert format_reason("unsure_skill", skill="other", hours_left=144, risk_reason=None, days_since=None) == "I'm not sure which skill this task tests. Pick one to continue."
    assert (
        format_reason("low_confidence", skill="sql", hours_left=144, risk_reason=None, days_since=None)
        == "I'm still learning your level in SQL. One quick check helps calibrate this."
    )


@pytest.mark.asyncio
async def test_profiles_and_two_deadlines(tmp_path):
    cfg = _make_settings(tmp_path)
    store = Store(cfg.kalo_db)
    flow = FlowService(store, cfg, runner=FakeRunner())

    prof = flow.load_profile("u1", "beginner")
    assert prof["sample"] is True
    by_id = {s["skill"]: s for s in prof["skills"]}
    assert 20 <= by_id["caching"]["score"] <= 30
    assert by_id["caching"]["confidence"] >= 0.4
    assert by_id["caching"]["days_since"] == 1.0
    assert by_id["testing"]["score"] >= 70
    assert by_id["sql"]["times_done"] == 0

    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91))):
        urgent = await flow.create_task("u1", "Add a cache to the product list", hours_left=1.0)
        later = await flow.create_task("u1", "Add a cache to the product list", hours_left=144.0)
    assert urgent["mode"] == "direct"
    assert urgent["rule"] == "urgent"
    assert later["mode"] == "lead"
    assert later["rule"] == "learn"
    assert later["reason"] == "Caching is new to you, the risk is low and you have 6 days."

    # Rusty expert profile: caching is rusty -> assist
    rprof = flow.load_profile("u2", "rusty_expert")
    rby = {s["skill"]: s for s in rprof["skills"]}
    assert rby["caching"]["rusty"] is True
    assert rby["caching"]["confidence"] > 0.4
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91))):
        rusty_task = await flow.create_task("u2", "Add a cache to the product list", hours_left=144.0)
    assert rusty_task["mode"] == "assist"
    assert rusty_task["rule"] == "practise"
    assert "40 days" in rusty_task["reason"]

    # Reset clears evidence/skills
    reset = flow.load_profile("u1", "reset")
    assert reset["profile"] == "default"
    assert reset["sample"] is False
    assert all(s["times_done"] == 0 for s in reset["skills"])


@pytest.mark.asyncio
async def test_lead_two_hints_fill_gaps_and_explain(tmp_path):
    cfg = _make_settings(tmp_path)
    store = Store(cfg.kalo_db)
    runner = FakeRunner()
    flow = FlowService(store, cfg, runner=runner)
    flow.load_profile("u1", "beginner")

    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91))):
        task = await flow.create_task("u1", "Add a cache to the product list", hours_left=144.0)
    assert task["state"] == "decided"
    assert task["mode"] == "lead"

    task = await flow.start_task("u1", task["id"])
    assert task["state"] == "collecting"
    assert task["prompt"]["kind"] == "lead"

    partial_check = {"main_parts": True, "data_flow": True, "edge_case": False, "done_criteria": False}
    with patch("sarvam.prism.check_design", new=AsyncMock(return_value=partial_check)):
        t1 = await flow.submit_answer("u1", task["id"], "Use a dict cache, lookup then fetch")
        assert t1["state"] == "collecting"
        assert t1["hints_used"] == 1
        assert t1["prompt"]["can_fill_gaps"] is False
        assert t1["prompt"]["missing_items"] == ["edge_case", "done_criteria"]

        # fill_gaps rejected before 2 hints
        with pytest.raises(FlowError):
            await flow.submit_answer("u1", task["id"], "", fill_gaps=True)

        t2 = await flow.submit_answer("u1", task["id"], "Still thinking about the flow")
        assert t2["state"] == "collecting"
        assert t2["hints_used"] == 2
        assert t2["prompt"]["can_fill_gaps"] is True

    # User chooses fill_gaps
    t3 = await flow.submit_answer("u1", task["id"], "", fill_gaps=True)
    if t3["state"] == "running":
        await flow.drain_background()
        t3 = flow.get_task("u1", task["id"])
    assert t3["state"] == "explain"
    assert t3["result"]["label"] == PREVIEW_LABEL
    assert "[KALO MODE: YOU LEAD]" in runner.briefs[0]

    # Verify design evidence was stored as 2/4 = 0.5 with hints=2
    ev_rows = [e for e in store.get_evidence_rows("u1", "caching") if e["kind"] == "design"]
    assert len(ev_rows) == 1
    assert ev_rows[0]["result"] == 0.5
    assert ev_rows[0]["hints"] == 2

    # Explain-back moves to done and sets skill_after
    with patch("sarvam.prism.score_answer", new=AsyncMock(return_value=0.82)):
        done = await flow.submit_answer("u1", task["id"], "We check cache first and expire entries with TTL so data stays fresh.")
    assert done["state"] == "done"
    assert done["skill_before"] is not None
    assert done["skill_after"] is not None


@pytest.mark.asyncio
async def test_prism_failures_fail_soft_and_never_score_zero(tmp_path):
    cfg = _make_settings(tmp_path)
    store = Store(cfg.kalo_db)
    runner = FakeRunner()
    flow = FlowService(store, cfg, runner=runner)

    # 1. Tagging failure -> needs_skill with notice
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag(ok=False))):
        task = await flow.create_task("u1", "force_prism_fail task", hours_left=144.0)
    assert task["state"] == "needs_skill"
    assert task["notice"] == PRISM_UNAVAILABLE_NOTICE

    # User picks skill -> needs self_rating first
    task = await flow.select_skill("u1", task["id"], "sql")
    assert task["state"] == "needs_level"
    assert task["needs_self_rating"] is True
    assert task["prompt"]["kind"] == "self_rating"

    # Self-rating stored once, moves to level question
    task = await flow.set_self_rating("u1", task["id"], 1)
    assert task["state"] == "needs_level"
    assert task["needs_self_rating"] is False
    assert task["prompt"]["kind"] == "level"

    # Level score returns None -> saved with notice, NO explain evidence added
    with patch("sarvam.prism.score_answer", new=AsyncMock(return_value=None)):
        task = await flow.submit_answer("u1", task["id"], "Indexes help lookups by avoiding full scans.")
    assert task["state"] == "decided"
    assert task["notice"] == UNSCORED_NOTICE
    assert task["dialogue"][-1]["score"] is None
    assert [e for e in store.get_evidence_rows("u1", "sql") if e["kind"] == "explain"] == []


@pytest.mark.asyncio
async def test_double_start_idempotent_and_restart_persists(tmp_path):
    cfg = _make_settings(tmp_path)
    store = Store(cfg.kalo_db)
    runner = FakeRunner(delay=0.05)
    flow = FlowService(store, cfg, runner=runner)
    flow.load_profile("u1", "beginner")

    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("testing", 0.9))):
        task = await flow.create_task("u1", "Write pytest tests for helper", hours_left=144.0)
    assert task["mode"] == "direct"

    # Concurrent double-click on Start
    res_a, res_b = await asyncio.gather(
        flow.start_task("u1", task["id"]),
        flow.start_task("u1", task["id"]),
    )
    await flow.drain_background()
    assert runner.calls == 1
    assert res_a["state"] in {"running", "explain"}
    assert res_b["state"] in {"running", "explain"}

    # Restart simulation: brand-new Store & FlowService pointing at same SQLite file
    store2 = Store(cfg.kalo_db)
    flow2 = FlowService(store2, cfg, runner=runner)
    reloaded = flow2.get_task("u1", task["id"])
    assert reloaded["state"] == "explain"
    assert reloaded["result"]["filename"] == "product_cache.py"
    assert reloaded["prompt"]["kind"] == "explain"


@pytest.mark.asyncio
async def test_override_risk_preview_and_isolation(tmp_path):
    cfg = _make_settings(tmp_path)
    store = Store(cfg.kalo_db)
    flow = FlowService(store, cfg, runner=FakeRunner())
    flow.load_profile("u1", "beginner")

    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91))):
        task = await flow.create_task("u1", "Add a cache to the product list", hours_left=144.0)

    # Preview writes nothing to SQLite and calls no model
    before_decisions = len(store.get_decisions_for_task("u1", task["id"]))
    preview = flow.preview_deadline("u1", task["id"], 1.0)
    assert preview["outcome"] == "direct"
    assert preview["rule"] == "urgent"
    assert len(store.get_decisions_for_task("u1", task["id"])) == before_decisions
    assert flow.get_task("u1", task["id"])["hours_left"] == 144.0

    # User lowers risk on a flagged task
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_mock_tag("caching", 0.91, prism_high_risk=True))):
        risky = await flow.create_task("u1", "Fix payments/refund.py cache", hours_left=144.0)
    assert risky["high_risk"] is True
    lowered = await flow.set_risk("u1", risky["id"], False)
    assert lowered["high_risk"] is False
    assert lowered["user_lowered_risk"] is True
    assert lowered["mode"] == "lead"

    # Re-selecting skill must NOT let model/signals override user_lowered_risk
    retagged = await flow.select_skill("u1", risky["id"], "caching")
    assert retagged["high_risk"] is False

    # Just do it override works and logs decision
    overridden = flow.set_mode("u1", task["id"], just_do_it=True)
    assert overridden["mode"] == "direct"
    assert overridden["rule"] == "override"
    assert overridden["reason"] == "You asked me to just do it."
    decisions = store.get_decisions_for_task("u1", task["id"])
    assert decisions[-1]["overridden_to"] == "direct"

    # Cross-user isolation
    with pytest.raises(FlowError) as exc:
        flow.get_task("u2", task["id"])
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_mcp_runner_stub_and_demo_runner_label(tmp_path):
    cfg = _make_settings(tmp_path, runner="mcp")
    mcp_runner = McpRunner(cfg)
    res = await mcp_runner.start({"text": "test"}, "brief")
    assert res.ok is False
    assert res.runner_status == "not_connected"
    assert res.error == NOT_CONNECTED_ERROR

    demo = DemoRunner(_make_settings(tmp_path, runner="demo"))
    fake_preview = type(
        "FakePreview",
        (),
        {
            "filename": "cache.py",
            "code": "x = 1",
            "explanation": "Simple example",
            "model": "mock-model",
            "ok": True,
            "error": None,
            "mock": True,
        },
    )()
    with patch("sarvam.chat.generate_code_preview", new=AsyncMock(return_value=fake_preview)):
        dres = await demo.start({"text": "test"}, "brief")
    assert dres.ok is True
    assert dres.result["label"] == "code preview, not executed"


def test_practise_reason_distinguishes_low_medium_and_rusty():
    from flow import format_reason

    low_reason = format_reason(
        "practise",
        skill="caching",
        hours_left=24.0,
        risk_reason=None,
        days_since=1.0,
        score=25.0,
    )
    assert low_reason == "Caching is new to you, but you only have 24 hours. You make the key decisions and I'll do the rest."

    mid_reason = format_reason(
        "practise",
        skill="caching",
        hours_left=24.0,
        risk_reason=None,
        days_since=1.0,
        score=55.0,
    )
    assert mid_reason == "You know some Caching. You make the key decisions and I'll do the rest."

    rusty_reason = format_reason(
        "practise",
        skill="caching",
        hours_left=144.0,
        risk_reason=None,
        days_since=40.0,
        score=85.0,
    )
    assert rusty_reason == "You haven't done Caching yourself in 40 days."
