"""Behavioral regressions for the failure-mode audit and lifecycle invariants."""
import asyncio
import io
import random
import socket
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import create_app, MAX_UPLOAD_BYTES
from config import Settings
from engine.skills import Evidence, _totals, assess
from engine.store import Store, format_utc
from flow import FlowError, FlowService, DESIGN_KEYS
from runners.base import RunnerResult
from sarvam.client import get_bytes, public_download_target, shared_http_client, post_json
from sarvam.dictate import parse_deadline_phrase, _resolve_tz, MAX_AUDIO_BYTES
from sarvam.docs import extract_safe_markdown
from sarvam.translate import clear_cache, translate_text


def settings(tmp_path, **overrides):
    return Settings(kalo_db=str(tmp_path / "audit.db"), kalo_mock=True, **overrides)


def test_memory_database_persists_and_is_isolated():
    one, two = Store(":memory:"), Store(":memory:")
    one.set_user_language("u", "hi-IN")
    assert one.get_user_language("u") == "hi-IN"
    assert two.get_user_language("u") == "en-IN"
    with TestClient(create_app(Settings(kalo_db=":memory:", kalo_mock=True))) as client:
        task = client.post("/tasks", json={"text": "Add cache", "hours_left": 1}).json()
        assert client.get(f"/tasks/{task['id']}").status_code == 200
    one.close()
    two.close()


def test_deadline_after_rating_uses_shared_level_prompt(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        task = client.post("/tasks", json={"text": "Add cache", "hours_left": 144}).json()
        assert task["needs_self_rating"]
        assert client.post(f"/tasks/{task['id']}/rating", json={"level": 2}).status_code == 200
        changed = client.post(f"/tasks/{task['id']}/deadline", json={"hours_left": 144})
        assert changed.status_code == 200
        assert changed.json()["prompt"]["kind"] == "level"
        assert not changed.json()["needs_self_rating"]


@pytest.mark.parametrize("state", ["running", "awaiting_approval", "explain", "done", "decided"])
def test_late_rating_cannot_mutate_lifecycle(tmp_path, state):
    app = create_app(settings(tmp_path))
    with TestClient(app) as client:
        task = client.post("/tasks", json={"text": "Add cache", "hours_left": 1}).json()
        uid = client.cookies["kalo_uid"]
        app.state.store.update_task(uid, task["id"], {"state": state, "prompt": {"kind": "sentinel"}})
        before = app.state.store.get_task(uid, task["id"])
        assert client.post(f"/tasks/{task['id']}/rating", json={"level": 3}).status_code == 400
        assert app.state.store.get_task(uid, task["id"]) == before
        assert app.state.store.get_evidence_rows(uid) == []


def test_english_polling_does_not_burn_translation_quota(tmp_path):
    app = create_app(settings(tmp_path, kalo_public=True))
    with TestClient(app) as client:
        task = client.post("/tasks", json={"text": "Add cache", "hours_left": 1}).json()
        for _ in range(5): assert client.get(f"/tasks/{task['id']}").status_code == 200
        assert app.state.store.count_rate_limit_today(client.cookies["kalo_uid"], "translate") == 0


@pytest.mark.asyncio
async def test_translation_quota_only_for_uncached_calls():
    clear_cache()
    consumed, calls = 0, 0
    async def quota():
        nonlocal consumed
        consumed += 1
        return consumed <= 1
    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"translated_text": "नमस्ते"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        args = dict(settings=Settings(sarvam_api_key="fake"), client=client, allow_call=quota)
        assert (await translate_text("Hello", "en-IN", **args)).text == "Hello"
        assert (await translate_text("Hello", "hi-IN", **args)).ok
        assert (await translate_text("Hello", "hi-IN", **args)).cached
        assert (await translate_text("Another question", "hi-IN", **args)).fallback_reason == "limit_reached"
    assert consumed == 2 and calls == 1


def test_cookie_rotation_cannot_bypass_past_work_limit(tmp_path):
    with TestClient(create_app(settings(tmp_path, kalo_public=True))) as client:
        for _ in range(30):
            client.cookies.clear()
            assert client.post("/profile/past-work/estimate", json={"summary": "Built SQL reports"}).status_code == 200
        client.cookies.clear()
        assert client.post("/profile/past-work/estimate", json={"summary": "Built SQL reports"}).status_code == 429


def test_atomic_quota_prevents_concurrent_overspend(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store = Store(tmp_path / "quota.db")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: store.reserve_rate_limit("calls", [(str(i), 100), ("ip:same-ip", 100)], 3) is None, range(20)))
    assert sum(results) == 3
    assert store.count_rate_limit_today_total("calls") == 6
    assert store.count_rate_limit_today("ip:same-ip", "calls") == 3


@pytest.mark.parametrize("endpoint,payload", [
    ("/speech/speak", {"text": "x" * 3001}),
    ("/dictation/transcribe", {"audio": "A" * (((MAX_UPLOAD_BYTES + 2) // 3) * 4 + 257)}),
    ("/tasks/missing/answer", {"text": "x" * 8001}),
    ("/tasks/missing/answer", {"reason": "x" * 2001}),
])
def test_request_fields_are_bounded(tmp_path, endpoint, payload):
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.post(endpoint, json=payload).status_code == 422


@pytest.mark.asyncio
async def test_chunked_body_capped_before_handler():
    from request_limits import BodySizeLimit
    handler, send = AsyncMock(), AsyncMock()
    messages = iter([{"type": "http.request", "body": b"123456", "more_body": True},
                     {"type": "http.request", "body": b"123456", "more_body": False}])
    async def receive(): return next(messages)
    await BodySizeLimit(handler, 10)({"type": "http", "headers": [], "method": "POST", "path": "/"}, receive, send)
    handler.assert_not_called()
    assert send.call_args_list[0].args[0]["status"] == 413


async def dns(monkeypatch, ip):
    async def resolve(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)


@pytest.mark.asyncio
@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "224.0.0.1"])
async def test_download_rejects_private_dns(monkeypatch, ip):
    await dns(monkeypatch, ip)
    assert await public_download_target("https://download.example/file.zip") is None
    assert await public_download_target("http://download.example/file.zip") is None


@pytest.mark.asyncio
async def test_download_pins_dns_preserves_tls_and_caps_stream(monkeypatch):
    await dns(monkeypatch, "93.184.216.34")
    seen = []
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(5): yield b"a" * 10
    def handler(request):
        seen.append(request)
        return httpx.Response(200, stream=Stream())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data, error = await get_bytes("https://download.example/a?sig=x", timeout=2, product="docs", model="docs", max_bytes=20, client=client)
    assert data is None and error == "download_too_large"
    assert seen[0].url.host == "93.184.216.34"
    assert seen[0].headers["host"] == "download.example"
    assert seen[0].extensions["sni_hostname"] == "download.example"
    assert "api-subscription-key" not in seen[0].headers


@pytest.mark.asyncio
async def test_download_does_not_follow_redirects(monkeypatch):
    await dns(monkeypatch, "93.184.216.34")
    calls = 0
    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        data, error = await get_bytes("https://download.example/a", timeout=2, product="docs", model="docs", client=client)
    assert data is None and error == "unsafe_url" and calls == 1


def test_pdf_retains_pages_in_natural_order():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for page in [10, 2, 1]: archive.writestr(f"page_{page}.md", f"Page {page}")
    assert extract_safe_markdown(buffer.getvalue()) == ("Page 1\n\nPage 2\n\nPage 10", None)


def test_dictation_limits_offsets_and_deadlines(tmp_path):
    assert MAX_AUDIO_BYTES == MAX_UPLOAD_BYTES
    now = datetime(2026, 12, 22, 10, tzinfo=timezone.utc)
    for phrase, expected in [("tomorrow at noon", 26), ("tomorrow at midnight", 38), ("next Friday", 248), ("Friday", 80), ("day after tomorrow", 56), ("parson", 56), ("परसों", 56), ("twelve hours", 12), ("tomorrow at 5 o'clock pm", 31), ("next Monday", 152)]:
        assert parse_deadline_phrase(phrase, "UTC", now=now) == expected
    assert parse_deadline_phrase("tomorrow at 5", "UTC", now=now) is None
    assert _resolve_tz(None, 1440).utcoffset(None) == timedelta(hours=5, minutes=30)
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.post("/tasks/dictate", data={"tz_offset_minutes": "1440"}, files={"file": ("t.webm", b"audio", "audio/webm")}).status_code == 422


def test_skill_optimization_preserves_original_scoring():
    rng = random.Random(17)
    for size in [1, 3, 8, 50, 200]:
        evidence = [Evidence(rng.choice(["design", "explain", "self_rating", "past_work"]), rng.random(), rng.randint(0, 70), rng.randint(0, 3), str(rng.randint(0, 8))) for _ in range(size)]
        n, total = _totals(evidence)
        misses = [abs(evidence[i].value - _totals(evidence[:i])[1] / _totals(evidence[:i])[0]) for i in range(1, size)]
        agreement = 1 - sum(misses[-5:]) / len(misses[-5:]) if misses else 1
        result = assess(evidence + [Evidence("legacy", 1, 0)])
        assert result["score"] == round(100 * total / n, 1)
        assert result["confidence"] == round(n / (n + 4) * agreement, 3)


@pytest.mark.asyncio
async def test_slow_database_does_not_block_event_loop(tmp_path, monkeypatch):
    store = Store(tmp_path / "slow.db")
    service = FlowService(store, settings(tmp_path))
    original, entered = store.fail_task_if_stale_running, threading.Event()
    def slow(*args, **kwargs):
        entered.set()
        time.sleep(0.12)
        return original(*args, **kwargs)
    monkeypatch.setattr(store, "fail_task_if_stale_running", slow)
    operation = asyncio.create_task(service.poll_task("u", "missing"))
    await asyncio.sleep(0.03)
    assert entered.is_set() and not operation.done()
    with pytest.raises(FlowError): await operation


@pytest.mark.asyncio
async def test_concurrent_mcp_polls_explain_once(tmp_path, monkeypatch):
    store = Store(tmp_path / "poll.db")
    runner = type("Runner", (), {"name": "mcp", "status": AsyncMock(return_value=RunnerResult(True, "mcp", "done", result={"explanation": "Actual output"}))})()
    service = FlowService(store, settings(tmp_path, runner="mcp"), runner=runner)
    task = await service.create_task("u", "Add cache", hours_left=1)
    store.update_task("u", task["id"], {"state": "running", "runner": "mcp", "runner_ref": "q1"})
    async def explain(*args):
        await asyncio.sleep(0.02)
        return {"kind": "explain", "question": "Why?"}
    spy = AsyncMock(side_effect=explain)
    monkeypatch.setattr(service, "_explain_prompt", spy)
    results = await asyncio.gather(*(service.poll_task("u", task["id"]) for _ in range(4)))
    assert all(r["state"] == "explain" for r in results)
    assert spy.await_count == runner.status.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("succeeds", [True, False])
async def test_demo_explains_actual_result_only_on_success(tmp_path, monkeypatch, succeeds):
    runner = type("Runner", (), {"name": "demo", "start": AsyncMock(return_value=RunnerResult(succeeds, "demo", "done", result={"explanation": "Generated retry queue"}))})()
    service = FlowService(Store(tmp_path / "run.db"), settings(tmp_path), runner=runner)
    spy = AsyncMock(return_value={"kind": "explain", "question": "Why?"})
    monkeypatch.setattr(service, "_explain_prompt", spy)
    task = await service.create_task("u", "Add cache", hours_left=1)
    await service.start_task("u", task["id"])
    await service.drain_background()
    if succeeds: assert spy.call_args.args[2] == "Generated retry queue"
    else: spy.assert_not_called()


@pytest.mark.asyncio
async def test_assist_preserves_dialogue_added_during_execution(tmp_path, monkeypatch):
    service = FlowService(Store(tmp_path / "dialogue.db"), settings(tmp_path))
    service.load_profile("u", "beginner")
    task = await service.create_task("u", "Add REST API validation", hours_left=144)
    await service.start_task("u", task["id"])
    async def execute(user_id, row, brief, extra_updates):
        dialogue = extra_updates["dialogue"] + [{"role": "system", "kind": "note", "text": "Runner event"}]
        service.store.update_task(user_id, row["id"], {"dialogue": dialogue})
    monkeypatch.setattr(service, "_execute_runner", execute)
    monkeypatch.setattr("sarvam.prism.score_answer", AsyncMock(return_value=0.8))
    result = await service.submit_answer("u", task["id"], "", option_id="opt_0", reason="A reason long enough to score")
    assert result["dialogue"][-1]["text"] == "Runner event"
    assert result["dialogue"][-2]["score"] == 0.8


@pytest.mark.asyncio
async def test_hint_cap_and_fill_gap_requirements(tmp_path, monkeypatch):
    service = FlowService(Store(tmp_path / "hints.db"), settings(tmp_path))
    service.load_profile("u", "beginner")
    task = await service.create_task("u", "Add cache", hours_left=144)
    await service.start_task("u", task["id"])
    service.store.update_task("u", task["id"], {"hints_used": 4, "checklist": {key: key == "main_parts" for key in DESIGN_KEYS}})
    check = AsyncMock(return_value={key: key == "main_parts" for key in DESIGN_KEYS})
    monkeypatch.setattr("sarvam.prism.check_design", check)
    hint = AsyncMock()
    monkeypatch.setattr(service, "_lead_hint", hint)
    await service.submit_answer("u", task["id"], "More design")
    hint.assert_not_called()
    execute = AsyncMock(return_value={"state": "running"})
    monkeypatch.setattr(service, "_execute_runner", execute)
    await service.submit_answer("u", task["id"], "", fill_gaps=True)
    assert "edge_case" in execute.call_args.args[2] and "done_criteria" in execute.call_args.args[2]


@pytest.mark.asyncio
async def test_failed_remote_cancel_keeps_task_running(tmp_path):
    runner = type("Runner", (), {"name": "mcp", "cancel": AsyncMock(return_value=RunnerResult(False, "mcp", "not_connected", error="Unavailable"))})()
    service = FlowService(Store(tmp_path / "cancel.db"), settings(tmp_path, runner="mcp"), runner=runner)
    task = await service.create_task("owner", "Add cache", hours_left=1)
    service.store.update_task("owner", task["id"], {"state": "running", "runner": "mcp", "runner_ref": "q1"})
    with pytest.raises(FlowError): await service.cancel_task("other", task["id"])
    runner.cancel.assert_not_called()
    with pytest.raises(FlowError): await service.cancel_task("owner", task["id"])
    assert service.store.get_task("owner", task["id"])["state"] == "running"


@pytest.mark.asyncio
async def test_shared_client_reused_and_closed(monkeypatch):
    created, original = [], httpx.AsyncClient
    def factory(*args, **kwargs):
        client = original(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True})))
        created.append(client)
        return client
    monkeypatch.setattr(httpx, "AsyncClient", factory)
    async with shared_http_client():
        for _ in range(3):
            data, error = await post_json("/check", {}, settings=Settings(sarvam_api_key="fake"), timeout=1, product="test", model="test")
            assert data == {"ok": True} and error is None
    assert len(created) == 1 and created[0].is_closed


def test_pruning_preserves_learning(tmp_path):
    store = Store(tmp_path / "prune.db")
    conn = store._connect()
    old = format_utc(datetime.now(timezone.utc) - timedelta(days=40))
    conn.execute("INSERT INTO usage (created_at) VALUES (?)", (old,))
    conn.execute("INSERT INTO rate_limits (created_at) VALUES (?)", (old,))
    conn.commit()
    conn.close()
    store.add_evidence("u", "sql", "design", 0.8)
    store.record_rate_limit("u", "test")
    store.prune_old_logs()
    assert len(store.get_evidence_rows("u")) == 1
    conn = store._connect()
    assert conn.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rate_limits").fetchone()[0] == 1
    conn.close()


@pytest.mark.parametrize("text", ["drop database example", "alter table users", "rotate api_key", "git push -f origin main", "terraform destroy", "kubectl delete deployment app", "chmod 777 config", "process credit card data"])
def test_destructive_risk_signals(text):
    from engine.risk import detect_risk_signal
    assert detect_risk_signal(text)


@pytest.mark.parametrize("text", ["Add a unit test with mock auth header", "delete temp cache files", "Parse words into tokens"])
def test_narrow_benign_contexts(text):
    from engine.risk import detect_risk_signal
    assert detect_risk_signal(text) is None
    assert detect_risk_signal(text + " in production") is not None
    assert detect_risk_signal(text + " and delete backups") is not None


@pytest.mark.asyncio
async def test_mcp_cancel_requires_remote_confirmation(tmp_path):
    import json
    from runners.mcp import McpRunner
    seen = []
    def handler(request):
        body = json.loads(request.content)
        seen.append(body["params"])
        data = {"ok": True} if body["params"]["name"] == "cancel_task" else {"status": "cancelled"}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(settings(tmp_path, runner="mcp", mcp_token="fake", mcp_agent="test"), client=client)
        result = await runner.cancel("q1")
    assert result.ok and result.runner_status == "cancelled"
    assert seen[0] == {"name": "cancel_task", "arguments": {"task": "q1"}}
    assert seen[1]["name"] == "get_quest"


@pytest.mark.asyncio
async def test_demo_cancel_prevents_late_completion(tmp_path):
    entered = asyncio.Event()
    async def slow_start(*args):
        entered.set()
        await asyncio.Event().wait()
    runner = type("Runner", (), {"name": "demo", "start": AsyncMock(side_effect=slow_start)})()
    service = FlowService(Store(tmp_path / "cancel-demo.db"), settings(tmp_path), runner=runner)
    task = await service.create_task("u", "Add cache", hours_left=1)
    await service.start_task("u", task["id"])
    await entered.wait()
    result = await service.cancel_task("u", task["id"])
    await service.drain_background()
    assert result["state"] == "failed" and result["runner_status"] == "cancelled"
    assert service.store.get_task("u", task["id"])["state"] == "failed"


@pytest.mark.asyncio
async def test_old_same_title_quest_cannot_be_recovered(tmp_path):
    import json
    from runners.mcp import McpRunner
    def handler(request):
        body = json.loads(request.content)
        if body["params"]["name"] == "create_quest":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"quests": [{"id": "old", "title": "Add cache"}]}}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(settings(tmp_path, runner="mcp", mcp_token="fake", mcp_agent="test"), client=client)
        result = await runner.start({"text": "Add cache"}, "brief")
    assert not result.ok and result.runner_ref is None


@pytest.mark.asyncio
async def test_parallel_tasks_do_not_duplicate_skill_self_rating(tmp_path):
    service = FlowService(Store(tmp_path / "ratings.db"), settings(tmp_path))
    first = await service.create_task("u", "Add cache", hours_left=144)
    second = await service.create_task("u", "Add cache", hours_left=144)
    results = await asyncio.gather(service.set_self_rating("u", first["id"], 1), service.set_self_rating("u", second["id"], 3), return_exceptions=True)
    assert sum(isinstance(result, FlowError) for result in results) == 1
    ratings = [row for row in service.store.get_evidence_rows("u") if row["kind"] == "self_rating"]
    assert len(ratings) == 1
    for task in [first, second]:
        refreshed = await service.poll_task("u", task["id"])
        assert not refreshed["needs_self_rating"]
        assert refreshed["prompt"]["kind"] == "level"


def test_memory_quota_is_safe_across_worker_threads():
    from concurrent.futures import ThreadPoolExecutor
    store = Store(":memory:")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: store.reserve_rate_limit("calls", [(str(i), 20)], 4) is None, range(12)))
    assert sum(results) == 4
    store.close()


@pytest.mark.asyncio
async def test_external_json_uses_same_download_guard(monkeypatch):
    from sarvam.client import get_json
    await dns(monkeypatch, "93.184.216.34")
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"value": 1})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data, error = await get_json("https://download.example/info", timeout=1, product="test", model="test", include_auth=False, client=client)
    assert data == {"value": 1} and error is None
    assert seen[0].url.host == "93.184.216.34"
    assert "api-subscription-key" not in seen[0].headers
