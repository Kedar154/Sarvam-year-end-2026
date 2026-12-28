"""Regression tests for the December 2026 bug audit, and for the fixes that came just before it."""
from __future__ import annotations

import asyncio
import io
import json
import math
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

import app as app_module
from config import Settings
from engine.risk import detect_risk_signal
from engine.skills import Evidence, assess
from engine.store import Store, format_utc
from flow import AGENT_APPROVAL_NOTICE, MAX_ANSWER_CHARS, FlowError, FlowService
from runners.base import RunnerResult
from runners.demo import friendly_error
from runners.mcp import McpRunner
from sarvam import translate as tr
from sarvam.client import get_bytes
from sarvam.dictate import _resolve_tz, parse_deadline_phrase
from sarvam.docs import extract_safe_markdown
from sarvam.prism import TagRiskResult

UID = "a" * 32
WEB = Path(__file__).resolve().parents[1] / "web"
CACHE_TASK = "Add a cache to the product list endpoint"


def _settings(**overrides) -> Settings:
    return Settings(**{"kalo_db": ":memory:", "kalo_mock": True, **overrides})


def _tag(skill: str = "caching", ok: bool = True) -> TagRiskResult:
    return TagRiskResult(
        skill=skill if ok else "other",
        tag_probability=0.95 if ok else 0.0,
        top_skills=[(skill, 0.95)] if ok else [],
        harm_probability=0.1,
        prism_high_risk=False,
        ok=ok,
    )


class RecordingRunner:
    name = "demo"

    def __init__(self) -> None:
        self.briefs: list[str] = []

    async def start(self, task, brief):
        self.briefs.append(brief)
        return RunnerResult(
            ok=True,
            runner="demo",
            runner_status="completed",
            runner_ref="r1",
            result={"filename": "cache.py", "code": "x", "explanation": "Uses a 60 second TTL."},
        )


def _flow(fake_runner=None, **overrides) -> FlowService:
    cfg = _settings(**overrides)
    return FlowService(Store(cfg.kalo_db), cfg, runner=fake_runner or RecordingRunner())


async def _task(flow: FlowService, hours: float | None = 144.0, *, text: str = CACHE_TASK, skill: str = "caching"):
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_tag(skill))):
        return await flow.create_task(UID, text, hours_left=hours)


async def _lead_task(flow: FlowService):
    flow.load_profile(UID, "beginner")
    task = await _task(flow)
    assert task["mode"] == "lead"
    return await flow.start_task(UID, task["id"])


def _client(**overrides) -> TestClient:
    return TestClient(app_module.create_app(_settings(**overrides)))


def _backdate(store: Store, task_id: str, column: str, **ago) -> None:
    conn = store._connect()
    stamp = format_utc(datetime.now(timezone.utc) - timedelta(**ago))
    conn.execute(f"UPDATE tasks SET {column} = ? WHERE id = ?", (stamp, task_id))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- decisions
@pytest.mark.asyncio
async def test_just_do_it_survives_a_deadline_change_and_matches_preview():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    task = await _task(flow)
    flow.set_mode(UID, task["id"], "direct", just_do_it=True)
    preview = flow.preview_deadline(UID, task["id"], 120)
    saved = flow.set_deadline(UID, task["id"], 120)
    assert (preview["mode"], saved["mode"], saved["rule"]) == ("direct", "direct", "override")


@pytest.mark.asyncio
async def test_unchecked_risk_is_never_handed_back_until_the_user_confirms():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_tag(ok=False))):
        task = await flow.create_task(UID, "Tidy the thing", hours_left=144.0)
    assert task["state"] == "needs_skill"
    task = await flow.select_skill(UID, task["id"], "caching")
    assert (task["mode"], task["rule"], task["risk_unknown"]) == ("direct", "risk_unknown", True)
    with pytest.raises(FlowError) as err:
        flow.set_mode(UID, task["id"], "lead")
    assert err.value.code == "confirmation_required"

    task = await flow.set_risk(UID, task["id"], False)
    assert (task["mode"], task["risk_unknown"]) == ("lead", False)


@pytest.mark.asyncio
async def test_unchecked_risk_result_waits_for_approval():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    with patch("sarvam.prism.tag_and_risk", new=AsyncMock(return_value=_tag(ok=False))):
        task = await flow.create_task(UID, "Tidy the thing", hours_left=144.0)
    await flow.select_skill(UID, task["id"], "caching")
    await flow.start_task(UID, task["id"])
    await flow.drain_background()
    assert flow.get_task(UID, task["id"])["state"] == "awaiting_approval"


@pytest.mark.parametrize(
    "text",
    [
        "Update the authentication flow",
        "Fix the OAuth callback",
        "Rotate API keys",
        "Deploy the site to live",
        "Force push the release branch",
        "git push --force origin main",
        "Drop column email from accounts",
        "Change JWT expiry",
        "Fix login bug",
        "पेमेंट ठीक करो",
        "यूज़र का डेटा डिलीट करो",
        "Write unit tests for checkout and then change the payment code",
    ],
)
def test_risky_words_are_found(text):
    assert detect_risk_signal(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Write unit tests for the checkout form",
        "Add a password strength meter",
        "Write docs for the delete button on the users page",
        "Style the login button",
        "Drag and drop table rows",
        "Add a dropdown to the table",
        "Fix live reload",
        "Implement OAuth PKCE flow",
    ],
)
def test_harmless_work_is_not_flagged(text):
    assert detect_risk_signal(text) is None


@pytest.mark.asyncio
async def test_deadline_counts_down_and_turns_a_late_start_into_direct():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    task = await _task(flow, 50.0)
    assert (task["hours_left"], task["mode"]) == (50.0, "lead")
    _backdate(flow.store, task["id"], "deadline_set_at", hours=48)
    assert flow.get_task(UID, task["id"])["hours_left"] == pytest.approx(2.0, abs=0.02)

    started = await flow.start_task(UID, task["id"])
    assert (started["state"], started["mode"], started["rule"]) == ("decided", "direct", "urgent")
    assert "deadline is close" in started["notice"]


@pytest.mark.asyncio
async def test_new_deadline_restarts_the_countdown():
    flow = _flow()
    task = await _task(flow, 50.0)
    _backdate(flow.store, task["id"], "deadline_set_at", hours=48)
    assert flow.set_deadline(UID, task["id"], 72)["hours_left"] == 72


def test_level_check_does_not_count_as_recent_practice():
    old = Evidence("explain", 0.9, 40, task_id="t1")
    check = Evidence("explain", 0.9, 0, task_id="t2", practice=False)
    res = assess([old, check])
    assert (res["days_since"], res["times_done"]) == (40, 1)


@pytest.mark.asyncio
async def test_changing_a_decision_clears_the_old_brief():
    flow = _flow()
    task = await _task(flow)
    for change in (
        lambda: flow.set_deadline(UID, task["id"], 100),
        lambda: flow.set_risk(UID, task["id"], True),
        lambda: flow.select_skill(UID, task["id"], "sql"),
    ):
        flow.store.update_task(UID, task["id"], {"brief": "OLD"})
        out = change()
        out = await out if asyncio.iscoroutine(out) else out
        assert out["brief"] is None


# ---------------------------------------------------------------- answers
@pytest.mark.asyncio
async def test_double_submit_saves_one_answer():
    flow = _flow()
    task = await _task(flow)
    await flow.set_self_rating(UID, task["id"], 1)

    async def slow_score(*_a, **_k):
        await asyncio.sleep(0.02)
        return 0.6

    with patch("sarvam.prism.score_answer", new=slow_score):
        first, second = await asyncio.gather(
            flow.submit_answer(UID, task["id"], "Invalidate on write."),
            flow.submit_answer(UID, task["id"], "Invalidate on write."),
        )
    assert first["state"] == second["state"] == "decided"
    rows = [r for r in flow.store.get_evidence_rows(UID, "caching") if r["kind"] == "explain"]
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_resending_the_whole_design_does_not_duplicate_it():
    flow = _flow()
    task = await _lead_task(flow)
    check = AsyncMock(return_value={"main_parts": True, "data_flow": False, "edge_case": False, "done_criteria": False})
    with patch("sarvam.prism.check_design", new=check):
        await flow.submit_answer(UID, task["id"], "Redis sits by the endpoint")
        await flow.submit_answer(UID, task["id"], "Redis sits by the endpoint. On a miss read the DB.")
    design = flow.store.get_task(UID, task["id"])["design_text"]
    assert design.count("Redis sits") == 1 and "On a miss" in design


@pytest.mark.asyncio
async def test_hints_stop_at_two_and_fill_gaps_keeps_typed_text():
    runner = RecordingRunner()
    flow = _flow(runner)
    task = await _lead_task(flow)
    check = AsyncMock(return_value={"main_parts": True, "data_flow": False, "edge_case": False, "done_criteria": False})
    hint = AsyncMock(return_value=("What about a miss?", True))
    with patch("sarvam.prism.check_design", new=check), patch.object(flow, "_lead_hint", new=hint):
        for part in ("one", "two", "three", "four"):
            task = await flow.submit_answer(UID, task["id"], f"part {part}")
    assert hint.await_count == 2
    assert task["hints_used"] == 2
    assert "Fill the gaps" in task["prompt"]["question"]

    await flow.submit_answer(UID, task["id"], "Entries expire after 60 seconds", fill_gaps=True)
    await flow.drain_background()
    assert "Entries expire after 60 seconds" in runner.briefs[-1]


@pytest.mark.asyncio
async def test_overlong_answers_are_refused():
    flow = _flow()
    task = await _task(flow)
    await flow.set_self_rating(UID, task["id"], 1)
    with pytest.raises(FlowError, match="under 4,000"):
        await flow.submit_answer(UID, task["id"], "x" * (MAX_ANSWER_CHARS + 1))


@pytest.mark.asyncio
async def test_explain_question_is_made_from_the_finished_result():
    flow = _flow()
    task = await _task(flow, 1.0)
    ask = AsyncMock(return_value={"kind": "explain", "question": "Why?"})
    with patch.object(flow, "_explain_prompt", new=ask):
        await flow.start_task(UID, task["id"])
        await flow.drain_background()
    assert ask.await_args.args[2] == "Uses a 60 second TTL."


# ---------------------------------------------------------------- profiles and task list
def test_loading_a_profile_asks_before_replacing_real_history():
    with _client() as client:
        assert client.post("/profile", json={"id": "beginner"}).status_code == 200
        assert client.post("/profile", json={"id": "rusty_expert"}).status_code == 200  # sample data only
        saved = client.post("/profile/past-work/save", json={"estimates": [{"skill": "sql", "level": "working"}]})
        assert saved.status_code == 200
        refused = client.post("/profile", json={"id": "reset"})
        assert (refused.status_code, refused.json()["code"]) == (409, "confirmation_required")
        assert client.post("/profile", json={"id": "reset", "confirm": True}).status_code == 200


def test_task_list_is_newest_first_and_private():
    app = app_module.create_app(_settings())
    with TestClient(app) as mine, TestClient(app) as other:
        for text in ("First task", "Second task"):
            mine.post("/tasks", json={"text": text, "hours_left": 1})
        assert [t["text"] for t in mine.get("/tasks").json()["tasks"]] == ["Second task", "First task"]
        assert other.get("/tasks").json()["tasks"] == []


# ---------------------------------------------------------------- public limits
def test_new_cookies_do_not_reset_the_limit_for_one_address(monkeypatch):
    monkeypatch.setattr("flow.MAX_PUBLIC_TASKS_PER_IP", 3)
    with _client(kalo_public=True) as client:
        codes = []
        for _ in range(4):
            client.cookies.clear()
            codes.append(client.post("/tasks", json={"text": "Tidy", "hours_left": 1}).status_code)
    assert codes == [201, 201, 201, 429]


def test_forwarded_address_is_used_only_behind_a_trusted_proxy(monkeypatch):
    monkeypatch.setattr("flow.MAX_PUBLIC_TASKS_PER_IP", 1)

    def codes(hops: int) -> list[int]:
        with _client(kalo_public=True, trusted_proxy_hops=hops) as client:
            out = []
            for spoofed in ("1.1.1.1", "2.2.2.2"):
                client.cookies.clear()
                headers = {"X-Forwarded-For": f"{spoofed}, 9.9.9.9"}
                out.append(client.post("/tasks", json={"text": "Tidy", "hours_left": 1}, headers=headers).status_code)
            return out

    assert codes(0) == [201, 429]  # header ignored
    assert codes(1) == [201, 429]  # the address the proxy saw, not the one the caller typed
    assert codes(2) == [201, 201]


@pytest.mark.asyncio
async def test_parallel_requests_cannot_pass_the_daily_limit(monkeypatch):
    monkeypatch.setattr("flow.MAX_PUBLIC_TASKS_PER_USER", 2)
    flow = _flow(kalo_public=True)

    async def slow_tag(*_a, **_k):
        await asyncio.sleep(0.02)
        return _tag()

    with patch("sarvam.prism.tag_and_risk", new=slow_tag):
        results = await asyncio.gather(
            *(flow.create_task(UID, CACHE_TASK, hours_left=1) for _ in range(5)), return_exceptions=True
        )
    assert sum(isinstance(r, FlowError) for r in results) == 3


def test_estimate_and_answer_have_daily_limits(monkeypatch):
    monkeypatch.setattr(app_module, "PUBLIC_ESTIMATE_USER_LIMIT", 1)
    monkeypatch.setattr(app_module, "PUBLIC_ANSWER_USER_LIMIT", 1)
    with _client(kalo_public=True) as client:
        body = {"summary": "Built REST APIs"}
        assert client.post("/profile/past-work/estimate", json=body).status_code == 200
        assert client.post("/profile/past-work/estimate", json=body).status_code == 429
        assert client.post("/tasks/none/answer", json={"text": "a"}).status_code == 404
        assert client.post("/tasks/none/answer", json={"text": "a"}).status_code == 429


def test_public_mode_hides_api_docs():
    with _client(kalo_public=True) as public, _client() as local:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert public.get(path).status_code == 404
            assert local.get(path).status_code == 200


# ---------------------------------------------------------------- translation
@pytest.mark.asyncio
async def test_translation_quota_counts_only_real_calls_and_failures_are_remembered():
    tr.clear_cache()
    calls: list[str] = []
    asked: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        text = json.loads(request.content)["input"]
        calls.append(text)
        if text == "broken":
            return httpx.Response(400, json={})
        return httpx.Response(200, json={"translated_text": "नमस्ते"})

    def allow() -> bool:
        asked.append(1)
        return True

    cfg = _settings(kalo_mock=False, sarvam_api_key="k")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        for text in ("hello", "hello", "broken", "broken", "use my_var", "use my_var"):
            await tr.translate_text(text, "hi-IN", settings=cfg, client=client, allow_call=allow)
        denied = await tr.translate_text("new", "hi-IN", settings=cfg, client=client, allow_call=lambda: False)
    assert calls == ["hello", "broken", "use my_var"]
    assert len(asked) == 3
    assert (denied.text, denied.fallback_reason) == ("new", "limit_reached")
    tr.clear_cache()


# ---------------------------------------------------------------- dictation
FRIDAY_2PM = datetime(2026, 12, 25, 8, 30, tzinfo=timezone.utc)  # 14:00 in India


@pytest.mark.parametrize(
    ("phrase", "hours"),
    [
        ("two and a half hours", 2.5),
        ("one and a half days", 36.0),
        ("an hour and a half", 1.5),
        ("dedh ghanta", 1.5),
        ("twelve hours", 12.0),
        ("couple of days", 48.0),
        ("day after tomorrow", 52.0),
        ("parso", 52.0),
        ("परसों शाम", 52.0),
        ("not urgent, by friday", 4.0),
        ("not urgent", None),
        ("urgent", 1.0),
        ("aaj raat 12 baje", 10.0),
        ("tonight at 12 am", 10.0),
        ("tomorrow at noon", 22.0),
        ("kal 5 baje", 27.0),
        ("kal raat 12 baje", 34.0),
        ("weekend", 28.0),
        ("end of the month", 148.0),
        ("next month", 720.0),
    ],
)
def test_spoken_deadlines(phrase, hours):
    assert parse_deadline_phrase(phrase, "Asia/Kolkata", now=FRIDAY_2PM) == hours


def test_oversized_dictation_is_413(monkeypatch):
    monkeypatch.setattr(app_module, "MAX_UPLOAD_BYTES", 30)
    with _client() as client:
        assert client.post("/dictation/transcribe", json={"audio": "A" * 400}).status_code == 413


# ---------------------------------------------------------------- connected agent
def _mcp_flow(status: RunnerResult | None = None):
    class FakeMcp:
        name = "mcp"

        async def start(self, task, brief):
            return RunnerResult(ok=True, runner="mcp", runner_status="todo", runner_ref="q1", runner_url="http://x/q1")

        async def status(self, ref):
            return status

    return _flow(FakeMcp(), runner="mcp")


@pytest.mark.asyncio
async def test_agent_server_error_keeps_the_task_running():
    async def handler(_request):
        return httpx.Response(503, text="busy")

    cfg = _settings(runner="mcp", mcp_token="t", mcp_agent="a")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await McpRunner(cfg, client=client).status("q1")
    assert res.runner_status == "not_connected"


@pytest.mark.asyncio
async def test_timeout_recovery_finds_this_task_and_skips_finished_ones():
    sent: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        params = json.loads(request.content)["params"]
        if params["name"] == "create_quest":
            sent.update(params["arguments"])
            raise httpx.ReadTimeout("slow")
        quests = [
            {"id": "same-words", "title": CACHE_TASK, "status": "todo"},
            {"id": "finished", "title": sent["title"], "status": "failed"},
            {"id": "right", "title": sent["title"], "status": "todo"},
        ]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"quests": quests}}})

    cfg = _settings(runner="mcp", mcp_token="t", mcp_agent="a")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await McpRunner(cfg, client=client).start({"id": "tsk_1", "text": CACHE_TASK}, "brief")
    assert res.runner_ref == "right"
    assert "tsk_1" in sent["title"]


@pytest.mark.asyncio
async def test_agent_task_without_a_reference_is_released():
    flow = _mcp_flow()
    task = await _task(flow, 1.0)
    flow.store.claim_task_for_run(UID, task["id"], allowed_states=("decided",))
    assert (await flow.poll_task(UID, task["id"]))["state"] == "running"
    _backdate(flow.store, task["id"], "updated_at", minutes=5)
    polled = await flow.poll_task(UID, task["id"])
    assert polled["state"] == "failed" and "never confirmed" in polled["error"]


@pytest.mark.asyncio
async def test_late_poll_does_not_reopen_a_finished_task():
    done = RunnerResult(ok=True, runner="mcp", runner_status="done", runner_ref="q1", result={"explanation": "ok"})
    flow = _mcp_flow(done)
    task = await _task(flow, 1.0)
    await flow.start_task(UID, task["id"])

    async def finish_meanwhile(*_a):
        flow.store.update_task(UID, task["id"], {"state": "done"})
        return {"kind": "explain", "question": "Why?"}

    with patch.object(flow, "_explain_prompt", new=finish_meanwhile):
        assert (await flow.poll_task(UID, task["id"]))["state"] == "done"
    assert flow.get_task(UID, task["id"])["state"] == "done"


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_approval_says_the_agent_still_needs_its_own_review(approved):
    review = RunnerResult(ok=True, runner="mcp", runner_status="review", runner_ref="q1", result={"explanation": "ok"})
    flow = _mcp_flow(review)
    task = await _task(flow, 1.0)
    await flow.start_task(UID, task["id"])
    assert (await flow.poll_task(UID, task["id"]))["state"] == "awaiting_approval"
    assert AGENT_APPROVAL_NOTICE in (await flow.approve_task(UID, task["id"], approved))["notice"]


# ---------------------------------------------------------------- preview runner and health
@pytest.mark.asyncio
async def test_code_preview_has_a_total_time_limit(monkeypatch):
    from sarvam import chat

    monkeypatch.setattr(chat, "CODE_TOTAL_BUDGET", 5.05)

    async def hang(**_kwargs):
        await asyncio.sleep(60)

    real_wait_for = asyncio.wait_for
    monkeypatch.setattr(chat, "_call_chat_json", hang)
    monkeypatch.setattr(chat.asyncio, "wait_for", lambda aw, timeout: real_wait_for(aw, timeout - 4.95))
    res = await chat.generate_code_preview("t", "b", settings=_settings(kalo_mock=False, sarvam_api_key="k"))
    assert (res.ok, res.error) == (False, "timeout")


def test_code_time_limits_stay_below_the_stuck_task_limit():
    import config

    assert config.CODE_TIMEOUT < config.CODE_TOTAL_BUDGET < 180 - 2 * config.COACH_TIMEOUT


def test_missing_key_is_reported_in_plain_words():
    with _client(kalo_mock=False) as client:
        assert client.get("/health").json()["runner_status"] == "needs_api_key"
    assert "SARVAM_API_KEY" in friendly_error("missing_api_key")
    for code in ("timeout", "http_429", "http_503", "invalid_json", "transport_error: ConnectError"):
        assert "_" not in friendly_error(code)


def test_favicon_is_served():
    with _client() as client:
        assert client.get("/favicon.ico").headers["content-type"].startswith("image/svg+xml")


@pytest.mark.asyncio
async def test_download_address_is_checked_after_dns(monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *_a, **_k: [(2, 1, 6, "", ("169.254.169.254", 443))])
    data, err = await get_bytes(
        "https://looks-public.example.com/f.zip", timeout=1, product="p", model="m", settings=_settings()
    )
    assert (data, err) == (None, "unsafe_url")


# ---------------------------------------------------------------- page
def test_page_keeps_the_fixes_that_live_in_javascript():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "sliderMoved && Number.isFinite" in js  # untouched slider never saves a deadline
    assert 'fd.append("language"' in js
    assert "Please pick a deadline first" in js
    level = js[js.index("function renderNeedsLevel(") : js.index("function renderDecisionCard(")]
    assert "generating code preview" not in level


# ---------------------------------------------------------------- evals and README
def test_risk_detection_eval_reports_misses_and_false_alarms():
    from evals.run import evaluate_risk_detection

    tasks = [
        {"id": "a", "text": "Rename a label", "high_risk": True, "hours_left": 100},
        {"id": "b", "text": "Deploy to prod", "high_risk": False, "hours_left": 100},
    ]
    res = evaluate_risk_detection(tasks)
    assert (res["missed"], res["false_alarms"], res["unsafe"]) == (["a"], ["b"], 1)


# ---------------------------------------------------------------- fixes merged just before the audit
def test_in_memory_store_keeps_data_between_connections():
    store = Store(":memory:")
    store.set_user_language(UID, "hi-IN")
    assert store.get_user_language(UID) == "hi-IN"
    assert Store(":memory:").get_user_language(UID) != "hi-IN"


def test_skill_scores_ignore_unknown_and_non_finite_evidence():
    good = Evidence("explain", 0.8, 1)
    assert assess([good, Evidence("mystery", 1.0, 1), Evidence("explain", math.nan, 1)]) == assess([good])
    assert Evidence("explain", 0.8, 1, hints=-3).value == 0.8


def test_past_work_is_saved_all_or_nothing():
    flow = _flow()
    with pytest.raises(FlowError):
        flow.save_past_work(UID, [{"skill": "sql", "level": "working"}, {"skill": "nope", "level": "working"}])
    assert flow.store.get_evidence_rows(UID, "sql") == []


@pytest.mark.asyncio
async def test_self_rating_is_refused_after_start():
    flow = _flow()
    task = await _task(flow, 1.0)
    await flow.start_task(UID, task["id"])
    await flow.drain_background()
    with pytest.raises(FlowError, match="after the task has started"):
        await flow.set_self_rating(UID, task["id"], 2)


@pytest.mark.asyncio
async def test_deadline_change_can_ask_a_level_question():
    flow = _flow()
    flow.store.add_evidence(UID, "caching", "self_rating", 0.2)
    task = await _task(flow, 1.0)
    changed = flow.set_deadline(UID, task["id"], 144)
    assert (changed["state"], changed["prompt"]["kind"]) == ("needs_level", "level")


def test_bad_timezone_offset_falls_back_to_india():
    assert _resolve_tz(None, 99999).utcoffset(None) == timedelta(hours=5, minutes=30)


def test_every_page_of_a_parsed_document_is_kept():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("page_1.md", "first page")
        zf.writestr("page_2.md", "second page")
    text, err = extract_safe_markdown(buf.getvalue())
    assert err is None and "first page" in text and "second page" in text


def test_quest_link_escapes_the_reference():
    url = McpRunner(_settings(mcp_web_url="http://x"))._quest_url("a&b=c/d")
    assert url == "http://x/world?quest=a%26b%3Dc%2Fd"


def test_session_cookie_lasts_a_year():
    with _client() as client:
        assert re.search(r"max-age=31536000", client.get("/health").headers["set-cookie"], re.IGNORECASE)


# ---------------------------------------------------------------- second list of 16 bugs
def test_weak_partial_prism_answer_does_not_look_certain():
    from sarvam.prism import parse_tag_and_risk

    weak = {"answers": {"skill": {"choice": "caching", "probabilities": {"caching": 0.001, "sql": 0.0001}}}}
    assert parse_tag_and_risk(weak).tag_probability < 0.70
    full = {"answers": {"skill": {"choice": "caching", "probabilities": {"caching": 0.8, "sql": 0.1}}}}
    assert parse_tag_and_risk(full).tag_probability == pytest.approx(0.8889)


@pytest.mark.asyncio
async def test_default_coding_model_has_a_second_choice(monkeypatch):
    from sarvam import chat

    tried: list[str] = []

    async def fake(**kwargs):
        tried.append(kwargs["model"])
        if len(tried) == 1:
            return None, "http_503"
        return kwargs["schema"](filename="a.py", code="x = 1", explanation="Sets x."), None

    monkeypatch.setattr(chat, "_call_chat_json", fake)
    res = await chat.generate_code_preview("t", "b", settings=_settings(kalo_mock=False, sarvam_api_key="k"))
    assert res.ok and tried == ["deepseekv4.1-flash-1017", "glm5.3"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("lang", "speaker"), [("hi-IN", "aparna_hi_customer"), ("en-IN", "simran_en_customer")])
async def test_voice_matches_the_language_when_the_docs_list_one(lang, speaker):
    from sarvam import speech

    send = AsyncMock(return_value=({"audios": ["AAAA"]}, None, 200, ""))
    with patch.object(speech, "post_json_detailed", new=send):
        await speech.speak_text("hi", language_code=lang, settings=_settings(kalo_mock=False, sarvam_api_key="k"))
        await speech.speak_text("hi", language_code=lang, speaker="x", settings=_settings(kalo_mock=False))
    assert [call.args[1]["speaker"] for call in send.await_args_list] == [speaker, "x"]


def test_coach_always_writes_english_for_translation():
    prompts = WEB.parent / "prompts"
    for name in ("level", "assist", "hint", "explain"):
        text = (prompts / f"coach_{name}.md").read_text(encoding="utf-8")
        assert "Always reply in simple English" in text and "same language" not in text


@pytest.mark.asyncio
async def test_text_already_in_the_target_script_is_not_translated_again():
    allow = AsyncMock()
    res = await tr.translate_text("कैश कब हटाएंगे?", "hi-IN", settings=_settings(kalo_mock=False), allow_call=allow)
    assert (res.text, res.fallback_reason) == ("कैश कब हटाएंगे?", "already_translated")
    allow.assert_not_called()


@pytest.mark.asyncio
async def test_double_start_asks_the_coach_once():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    task = await _task(flow, skill="rest_api")
    assert task["mode"] == "assist"

    async def slow_prompt(*_a):
        await asyncio.sleep(0.02)
        return {"kind": "assist", "question": "Which?", "options": ["A"]}

    with patch.object(flow, "_assist_prompt", side_effect=slow_prompt) as ask:
        await asyncio.gather(flow.start_task(UID, task["id"]), flow.start_task(UID, task["id"]))
    assert ask.call_count == 1


@pytest.mark.asyncio
async def test_just_do_it_wins_over_an_answer_still_being_scored():
    flow = _flow()
    task = await _task(flow)
    await flow.set_self_rating(UID, task["id"], 1)

    async def click_meanwhile(*_a, **_k):
        flow.set_mode(UID, task["id"], "direct", just_do_it=True)
        return 0.6

    with patch("sarvam.prism.score_answer", new=click_meanwhile):
        out = await flow.submit_answer(UID, task["id"], "Invalidate on write.")
    assert (out["mode"], out["rule"]) == ("direct", "override")


@pytest.mark.asyncio
async def test_scoring_keeps_dialogue_added_while_the_task_starts():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    task = await _task(flow, skill="rest_api")
    task = await flow.start_task(UID, task["id"])
    real = flow._execute_runner

    async def run_and_note(user_id, row, brief, *, extra_updates=None):
        extra_updates["dialogue"] = extra_updates["dialogue"] + [{"role": "system", "kind": "note", "text": "extra"}]
        return await real(user_id, row, brief, extra_updates=extra_updates)

    with patch.object(flow, "_execute_runner", new=run_and_note), patch(
        "sarvam.prism.score_answer", new=AsyncMock(return_value=0.7)
    ):
        out = await flow.submit_answer(UID, task["id"], selected_option=task["prompt"]["options"][0], reason="Simple")
    await flow.drain_background()
    assert [(d["kind"], d.get("score")) for d in out["dialogue"]] == [("assist", 0.7), ("note", None)]


@pytest.mark.asyncio
async def test_self_rating_only_when_asked():
    flow = _flow()
    flow.load_profile(UID, "beginner")
    task = await _task(flow)
    assert task["state"] == "decided"
    with pytest.raises(FlowError, match="not asking"):
        await flow.set_self_rating(UID, task["id"], 2)


@pytest.mark.asyncio
async def test_download_limits_size_and_checks_redirects(monkeypatch):
    import asyncio
    import socket
    async def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/moved":
            assert "api-subscription-key" in request.headers
            return httpx.Response(302, headers={"location": "https://b.example.com/file"})
        if path == "/evil":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})
        if path == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        assert "api-subscription-key" not in request.headers
        return httpx.Response(200, content=b"x" * 100)

    cfg = _settings(kalo_mock=False, sarvam_api_key="k")

    async def get(path: str, **kwargs):
        return await get_bytes(
            f"https://a.example.com{path}", timeout=1, product="p", model="m", settings=cfg, client=client, **kwargs
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await get("/moved", include_auth=True) == (b"x" * 100, None)
        assert await get("/evil") == (None, "unsafe_url")
        assert await get("/loop") == (None, "too_many_redirects")
        assert await get("/file", max_bytes=99) == (None, "download_too_large")


def test_document_pages_are_in_number_order():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for page in (10, 2, 1):
            zf.writestr(f"page_{page}.md", f"p{page}")
    assert extract_safe_markdown(buf.getvalue())[0] == "p1\n\np2\n\np10"


def test_wal_mode_is_set_once(tmp_path):
    store = Store(tmp_path / "k.db")
    conn = store._connect()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    seen: list[str] = []
    with patch("sqlite3.connect") as fake:
        fake.return_value.execute.side_effect = seen.append
        store._connect()
    assert not any("journal_mode" in sql for sql in seen)


def test_old_logs_are_pruned():
    store = Store(":memory:")
    conn = store._connect()
    old = format_utc(datetime.now(timezone.utc) - timedelta(days=60))
    conn.execute("INSERT INTO usage (product, created_at) VALUES ('p', ?)", (old,))
    conn.execute("INSERT INTO rate_limits (user_id, bucket, created_at) VALUES ('u', 'b', ?)", (old,))
    conn.commit()
    store.log_usage("new", "m", 1, True, "ok")
    store.prune_old_logs()
    assert [r["product"] for r in conn.execute("SELECT product FROM usage")] == ["new"]
    assert conn.execute("SELECT COUNT(*) FROM rate_limits").fetchone()[0] == 0
    conn.close()


@pytest.mark.parametrize(
    ("phrase", "hours"),
    [
        ("at the end of tomorrow", 28.0),
        ("at work today", 4.0),
        ("1 hour 30 minutes", 1.5),
        ("2 days and 4 hours", 52.0),
        ("next friday", 172.0),
        ("next monday", 76.0),
        ("by friday", 4.0),
    ],
)
def test_more_spoken_deadlines(phrase, hours):
    assert parse_deadline_phrase(phrase, "Asia/Kolkata", now=FRIDAY_2PM) == hours


def test_next_friday_on_a_tuesday_is_next_week():
    tuesday = datetime(2026, 12, 22, 12, 30, tzinfo=timezone.utc)  # 18:00 in India
    assert parse_deadline_phrase("next friday", "Asia/Kolkata", now=tuesday) == 240.0
    assert parse_deadline_phrase("this friday", "Asia/Kolkata", now=tuesday) == 72.0


def test_dictation_over_the_sarvam_limit_is_413(monkeypatch):
    monkeypatch.setattr("sarvam.dictate.MAX_AUDIO_BYTES", 10)
    with _client() as client:
        files = {"file": ("t.webm", b"x" * 11, "audio/webm")}
        assert client.post("/tasks/dictate", files=files).status_code == 413


def test_other_websites_cannot_post_here():
    with _client() as client:
        body = {"text": "Tidy", "hours_left": 1}
        assert client.post("/tasks", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.post("/tasks", json=body, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 201


@pytest.mark.asyncio
async def test_internal_errors_do_not_show_raw_text():
    class Broken:
        name = "demo"

        async def start(self, task, brief):
            raise RuntimeError("secret-key-123 at /srv/app")

    flow = _flow(Broken())
    task = await _task(flow, 1.0)
    await flow.start_task(UID, task["id"])
    await flow.drain_background()
    failed = flow.get_task(UID, task["id"])
    assert failed["state"] == "failed" and "secret-key-123" not in failed["error"]


@pytest.mark.asyncio
async def test_passed_deadline_reads_naturally():
    flow = _flow()
    assert "deadline is here" in (await _task(flow, 0.0))["reason"]


def _run_recorder_script(body: str) -> dict:
    """Run the page's real recording functions in Node with a fake microphone."""
    import subprocess

    js = (WEB / "app.js").read_text(encoding="utf-8")
    first = js[js.index("function startRecordTimer(") : js.index("function clearPolling()")]
    second = js[js.index("function pickAudioMimeType()") : js.index("async function uploadDocForText(")]
    third = js[js.index("function startDictateTaskRecording(") : js.index("function setupNewTaskForm()")]
    script = """
const MAX_RECORD_SECONDS = 25; const uploads = []; const timers = new Set();
const setInterval = () => { const t = {}; timers.add(t); return t; };
const clearInterval = (t) => timers.delete(t);
const appState = { recorder: null, recorderStream: null, recorderTarget: null };
const showToast = () => {}, updateMockBanner = () => {}, formatHours = String;
const document = { querySelectorAll: () => [] };
const streams = [];
const navigator = { mediaDevices: { getUserMedia: async () => {
  const s = { live: true, getTracks: () => [{ stop() { s.live = false; } }] }; streams.push(s); return s; } } };
class MediaRecorder {
  static isTypeSupported(t) { return t === "audio/mp4"; }
  constructor(_s, o) { this.state = "inactive"; this.mimeType = o.mimeType; this.l = {}; }
  addEventListener(n, f) { this.l[n] = f; }
  start() { this.state = "recording"; }
  stop() { this.state = "inactive"; setTimeout(() => {
    const e = { data: new Blob(["abc"], { type: this.mimeType }) };
    (this.ondataavailable || this.l.dataavailable)(e); (this.onstop || this.l.stop)(); }, 5); }
}
const window = {};
async function apiJson(path, o) { uploads.push([path, o.body.get("file").name]); return { ok: true, text: "t", task_text: "t" }; }
const node = () => ({ textContent: "", value: "", classList: { add() {}, remove() {} }, setAttribute() {}, focus() {} });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
""" + first + second + third + "\n(async () => { " + body + " })();"
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(proc.stdout)


def test_cancelled_dictation_is_not_uploaded_and_mp4_keeps_its_name():
    res = _run_recorder_script(
        """
        const ta = node();
        startDictateTaskRecording(node(), node(), ta); await wait(5);
        stopRecording(true); await wait(20);
        const cancelled = uploads.length;
        startDictateTaskRecording(node(), node(), ta); await wait(5);
        stopRecording(false); await wait(20);
        console.log(JSON.stringify({ cancelled, uploads, live: streams.filter((s) => s.live).length }));
        """
    )
    assert res == {"cancelled": 0, "uploads": [["/tasks/dictate", "task.mp4"]], "live": 0}


def test_switching_microphones_keeps_the_new_recording():
    res = _run_recorder_script(
        """
        const opts = (key) => ({ button: node(), statusNode: node(), targetKey: key, onTranscript() {} });
        await toggleMicRecording(opts("a"));
        await toggleMicRecording(opts("b"));
        await wait(20);
        const during = { target: appState.recorderTarget, live: streams.map((s) => s.live), timers: timers.size };
        stopRecording(false); await wait(20);
        console.log(JSON.stringify({ during, after: streams.map((s) => s.live), timers: timers.size, n: uploads.length }));
        """
    )
    assert res["during"] == {"target": "b", "live": [False, True], "timers": 1}
    assert (res["after"], res["timers"], res["n"]) == ([False, False], 0, 2)
