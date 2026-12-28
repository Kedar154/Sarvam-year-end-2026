"""Tests for async MCP McpRunner, non-blocking flow polling, and restart survival."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

KALO_DIR = Path(__file__).resolve().parent.parent
if str(KALO_DIR) not in sys.path:
    sys.path.insert(0, str(KALO_DIR))

from app import create_app
from config import Settings
from runners.mcp import McpRunner, NOT_CONNECTED_ERROR


def _make_settings(
    tmp_path: Path,
    *,
    runner: str = "mcp",
    mcp_token: str = "tok_secret_12345",
    mcp_agent: str = "coder-bot",
    mcp_url: str = "http://127.0.0.1:8081/mcp",
    mcp_web_url: str = "http://localhost:3000",
    db_name: str = "kalo_test.db",
) -> Settings:
    return Settings(
        kalo_db=str(tmp_path / db_name),
        kalo_mock=True,
        kalo_public=False,
        runner=runner,
        mcp_token=mcp_token,
        mcp_agent=mcp_agent,
        mcp_url=mcp_url,
        mcp_web_url=mcp_web_url,
    )


def _rpc_json(structured: dict, *, is_error: bool = False, text: str | None = None) -> httpx.Response:
    result: dict = {"isError": is_error}
    if text is not None:
        result["content"] = [{"type": "text", "text": text}]
    else:
        result["structuredContent"] = structured
    return httpx.Response(
        200,
        headers={"Content-Type": "application/json"},
        json={"jsonrpc": "2.0", "id": 1, "result": result},
    )


@pytest.mark.asyncio
async def test_start_returns_immediately_and_ignores_returned_url(tmp_path: Path) -> None:
    seen: list[tuple[httpx.Request, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append((request, body))
        return _rpc_json(
            {
                "quest_id": "q-abc-123",
                "status": "todo",
                "url": "https://untrusted.example.com/world?quest=wrong",
            }
        )

    cfg = _make_settings(tmp_path, mcp_web_url="http://localhost:3000/")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        long_title = "\n\n  " + ("A" * 140) + "\nsecond line ignored"
        res = await runner.start(
            {"text": long_title, "high_risk": True, "repo": "acme/demo", "time_limit_minutes": 2},
            "Build it carefully.",
        )

    assert len(seen) == 1
    req, body = seen[0]
    assert str(req.url) == cfg.mcp_url
    assert req.headers["authorization"] == f"Bearer {cfg.mcp_token}"
    assert "application/json" in req.headers["accept"]
    assert "text/event-stream" in req.headers["accept"]
    assert body["jsonrpc"] == "2.0"
    assert body["method"] == "tools/call"
    assert body["params"]["name"] == "create_quest"
    args = body["params"]["arguments"]
    assert args["agent"] == "coder-bot"
    assert len(args["title"]) == 120
    assert args["title"].startswith("A" * 80)
    assert " [kalo:" in args["title"]
    assert args["brief"] == "Build it carefully."
    assert args["review"] is True
    assert args["time_limit_minutes"] == 5  # clamped from 2 to 5
    assert args["repo"] == "acme/demo"

    assert res.ok is True
    assert res.runner == "mcp"
    assert res.runner_status == "todo"
    assert res.runner_ref == "q-abc-123"
    assert res.runner_url == "http://localhost:3000/world?quest=q-abc-123"
    assert res.result is None


@pytest.mark.asyncio
async def test_sse_response_parsing(tmp_path: Path) -> None:
    sse_body = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{"pct":10}}\n\n'
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":1,"result":{"structuredContent":{"quest_id":"q-sse-1","status":"todo"}}}\n\n'
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text=sse_body,
        )

    cfg = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        res = await runner.start({"text": "Add caching layer"}, "brief")

    assert res.ok is True
    assert res.runner_ref == "q-sse-1"
    assert res.runner_status == "todo"
    assert res.runner_url == "http://localhost:3000/world?quest=q-sse-1"


@pytest.mark.asyncio
async def test_content_text_json_fallback(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _rpc_json(
            {},
            text=json.dumps({"id": "q-text-99", "status": "todo"}),
        )

    cfg = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        res = await runner.start({"text": "Fallback payload task"}, "brief")

    assert res.ok is True
    assert res.runner_ref == "q-text-99"
    assert res.runner_url == "http://localhost:3000/world?quest=q-text-99"


@pytest.mark.asyncio
async def test_create_quest_timeout_calls_list_quests_and_recovers(tmp_path: Path) -> None:
    calls: list[str] = []
    created_title = ""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        nonlocal created_title
        name = body["params"]["name"]
        calls.append(name)
        if name == "create_quest":
            created_title = body["params"]["arguments"]["title"]
            raise httpx.ReadTimeout("timed out")
        if name == "list_quests":
            return _rpc_json(
                {
                    "quests": [
                        {"id": "q-other", "title": "Something else"},
                        {"id": "q-old", "title": "Fix cache invalidation"},
                        {"id": "q-recovered-42", "title": created_title},
                    ]
                }
            )
        raise AssertionError(f"Unexpected tool call: {name}")

    cfg = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        res = await runner.start({"text": "Fix cache invalidation\nMore details"}, "brief")

    assert calls == ["create_quest", "list_quests"]
    assert res.ok is True
    assert res.runner_status == "todo"
    assert res.runner_ref == "q-recovered-42"
    assert res.runner_url == "http://localhost:3000/world?quest=q-recovered-42"


@pytest.mark.asyncio
async def test_create_quest_timeout_without_match_returns_not_connected(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        name = body["params"]["name"]
        calls.append(name)
        if name == "create_quest":
            raise httpx.ReadTimeout("timed out")
        return _rpc_json({"quests": [{"id": "q-other", "title": "Unrelated"}]})

    cfg = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        res = await runner.start({"text": "Unique missing quest"}, "brief")

    assert calls == ["create_quest", "list_quests"]
    assert res.ok is False
    assert res.runner_status == "not_connected"
    assert res.runner_ref is None


@pytest.mark.asyncio
async def test_missing_token_or_agent_and_connect_error_keep_task_ready(tmp_path: Path) -> None:
    cfg_no_token = _make_settings(tmp_path, mcp_token="", mcp_agent="coder-bot")
    res_no_token = await McpRunner(cfg_no_token).start({"text": "Test task"}, "brief")
    assert res_no_token.ok is False
    assert res_no_token.runner_status == "not_connected"
    assert res_no_token.error == NOT_CONNECTED_ERROR

    cfg_no_agent = _make_settings(tmp_path, mcp_token="tok_abc", mcp_agent="   ")
    res_no_agent = await McpRunner(cfg_no_agent).start({"text": "Test task"}, "brief")
    assert res_no_agent.ok is False
    assert res_no_agent.runner_status == "not_connected"
    assert res_no_agent.error == NOT_CONNECTED_ERROR

    # Connection error keeps task in state="ready" via API.
    def fail_connect(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_connect)) as client:
        app.state.flow._runner = McpRunner(cfg, client=client)
        with TestClient(app) as http:
            h = http.get("/health").json()
            assert h["runner"] == "mcp"
            assert h["runner_status"] == "ready"
            assert cfg.mcp_token not in json.dumps(h)

            created = http.post(
                "/tasks",
                json={"text": "Add a cache to product list", "hours_left": 1, "high_risk": False},
            ).json()
            assert created["state"] == "decided"
            started = http.post(f"/tasks/{created['id']}/start").json()
            assert started["state"] == "ready"
            assert started["runner_status"] == "not_connected"
            assert "mcp" in (started["error"] or "").lower()
            assert cfg.mcp_token not in json.dumps(started)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kalo_status,expected_ok,expected_status,has_result",
    [
        ("todo", True, "working", False),
        ("planning", True, "working", False),
        ("in_progress", True, "working", False),
        ("plan_review", True, "plan_review", False),
        ("review", True, "review", True),
        ("done", True, "done", True),
        ("failed", False, "failed", False),
        ("cancelled", False, "cancelled", False),
    ],
)
async def test_status_maps_all_kalo_statuses(
    tmp_path: Path,
    kalo_status: str,
    expected_ok: bool,
    expected_status: str,
    has_result: bool,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["params"]["name"] == "get_quest"
        assert body["params"]["arguments"] == {"quest": "q-1"}
        return _rpc_json(
            {
                "id": "q-1",
                "title": "Add cache",
                "status": kalo_status,
                "branch": "feat/cache",
                "pr_url": "https://github.com/acme/demo/pull/7",
                "result": "Implemented TTL cache with tests.",
                "error": "Build failed" if kalo_status == "failed" else None,
                "url": "https://untrusted.example.com/wrong",
            }
        )

    cfg = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        res = await runner.status("q-1")

    assert res.ok is expected_ok
    assert res.runner == "mcp"
    assert res.runner_status == expected_status
    assert res.runner_ref == "q-1"
    assert res.runner_url == "http://localhost:3000/world?quest=q-1"
    if has_result:
        assert isinstance(res.result, dict)
        assert res.result["filename"] == "https://github.com/acme/demo/pull/7"
        assert res.result["code"] == "Implemented TTL cache with tests."
        assert "feat/cache" in res.result["explanation"]
        assert res.result["model"] == "mcp"
        assert res.result["label"] == "mcp task result"
        assert res.result["mock"] is False
    else:
        assert res.result is None

    if kalo_status == "failed":
        assert res.error == "Build failed"
    elif kalo_status == "cancelled":
        assert "cancelled" in (res.error or "").lower()


@pytest.mark.asyncio
async def test_token_never_appears_in_error_messages(tmp_path: Path) -> None:
    secret = "tok_ultra_secret_xyz987"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        name = body["params"]["name"]
        if name == "create_quest":
            return _rpc_json({}, is_error=True, text=f"Auth rejected bearer {secret}")
        return httpx.Response(
            500,
            headers={"Content-Type": "application/json"},
            json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": f"Boom with {secret}"}},
        )

    cfg = _make_settings(tmp_path, mcp_token=secret)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = McpRunner(cfg, client=client)
        start_res = await runner.start({"text": "Task"}, "brief")
        status_res = await runner.status("q-1")

    assert start_res.ok is False
    assert start_res.error is not None and secret not in start_res.error
    assert "[redacted]" in start_res.error
    assert status_res.ok is False
    assert status_res.error is not None and secret not in status_res.error
    assert "[redacted]" in status_res.error


@pytest.mark.asyncio
async def test_restart_survival_low_risk_and_high_risk(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, db_name="restart.db")
    quest_state = {"status": "todo"}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        name = body["params"]["name"]
        if name == "create_quest":
            title = body["params"]["arguments"]["title"]
            qid = "q-high" if "prod" in title.lower() else "q-low"
            return _rpc_json({"quest_id": qid, "status": "todo"})
        if name == "get_quest":
            qid = body["params"]["arguments"]["quest"]
            if quest_state["status"] == "unreachable":
                raise httpx.ConnectError("temporary outage")
            return _rpc_json(
                {
                    "id": qid,
                    "title": "Quest title",
                    "status": quest_state["status"],
                    "branch": "feat/kalo",
                    "pr_url": f"https://github.com/acme/demo/pull/{qid}",
                    "result": "Done cleanly.",
                    "error": "Agent crashed" if quest_state["status"] == "failed" else None,
                }
            )
        raise AssertionError(f"Unexpected tool call: {name}")

    # Phase 1: create and start both tasks on first app instance.
    app1 = create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        app1.state.flow._runner = McpRunner(cfg, client=client)
        with TestClient(app1) as http1:
            t_low = http1.post(
                "/tasks",
                json={"text": "Add a cache to list endpoint", "hours_left": 1, "high_risk": False},
            ).json()
            s_low = http1.post(f"/tasks/{t_low['id']}/start").json()
            assert s_low["state"] == "running"
            assert s_low["runner"] == "mcp"
            assert s_low["runner_ref"] == "q-low"
            assert s_low["runner_url"] == "http://localhost:3000/world?quest=q-low"

            t_high = http1.post(
                "/tasks",
                json={"text": "Update prod billing webhook", "hours_left": 1, "high_risk": True},
            ).json()
            s_high = http1.post(f"/tasks/{t_high['id']}/start").json()
            assert s_high["state"] == "running"
            assert s_high["runner_ref"] == "q-high"
            cookies = dict(http1.cookies)

    # Phase 2: simulate restart with brand-new app instance on same SQLite DB.
    app2 = create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        app2.state.flow._runner = McpRunner(cfg, client=client)
        with TestClient(app2, cookies=cookies) as http2:
            # Transient outage keeps running state intact.
            quest_state["status"] = "unreachable"
            polled_down = http2.get(f"/tasks/{t_low['id']}").json()
            assert polled_down["state"] == "running"
            assert "unreachable" in (polled_down["notice"] or "").lower()

            # plan_review keeps running with notice.
            quest_state["status"] = "plan_review"
            polled_plan = http2.get(f"/tasks/{t_low['id']}").json()
            assert polled_plan["state"] == "running"
            assert polled_plan["runner_status"] == "plan_review"
            assert "review" in (polled_plan["notice"] or "").lower()

            # working clears transient notice.
            quest_state["status"] = "in_progress"
            polled_work = http2.get(f"/tasks/{t_low['id']}").json()
            assert polled_work["state"] == "running"
            assert polled_work["runner_status"] == "working"
            assert polled_work["notice"] is None

            # done on low-risk task -> explain.
            quest_state["status"] = "done"
            polled_low_done = http2.get(f"/tasks/{t_low['id']}").json()
            assert polled_low_done["state"] == "explain"
            assert polled_low_done["runner_status"] == "done"
            assert polled_low_done["result"]["code"] == "Done cleanly."
            assert polled_low_done["prompt"]["kind"] == "explain"

            # done on high-risk task -> awaiting_approval.
            polled_high_done = http2.get(f"/tasks/{t_high['id']}").json()
            assert polled_high_done["state"] == "awaiting_approval"
            assert polled_high_done["approval_status"] == "pending"
            assert polled_high_done["runner_status"] == "done"
            assert polled_high_done["result"]["code"] == "Done cleanly."


def test_health_reports_not_connected_when_kalo_config_incomplete(tmp_path: Path) -> None:
    cfg_missing_agent = _make_settings(tmp_path, mcp_token="tok_present", mcp_agent="")
    with TestClient(create_app(cfg_missing_agent)) as http:
        body = http.get("/health").json()
        assert body["runner"] == "mcp"
        assert body["mcp_token_set"] is True
        assert body["runner_status"] == "not_connected"

    cfg_missing_token = _make_settings(tmp_path, mcp_token="", mcp_agent="coder-bot")
    with TestClient(create_app(cfg_missing_token)) as http:
        body = http.get("/health").json()
        assert body["runner"] == "mcp"
        assert body["mcp_token_set"] is False
        assert body["runner_status"] == "not_connected"
