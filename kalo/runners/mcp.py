"""Async MCP runner for Kalo (create_quest, list_quests, get_quest)."""
from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

from config import Settings, get_settings
from runners.base import RunnerResult
from sarvam.client import http_client_context

NOT_CONNECTED_ERROR = "MCP runner is not connected"
DEFAULT_TIME_LIMIT_MINUTES = 30
MIN_TIME_LIMIT_MINUTES = 5
MAX_TIME_LIMIT_MINUTES = 1440


class _McpError(Exception):
    """Structured MCP/HTTP error returned by MCP server."""


class _McpTemporaryError(_McpError):
    """The server is busy or restarting. The quest itself may be fine."""


TEMPORARY_HTTP_STATUSES = {408, 425, 429}
FINISHED_STATUSES = {"done", "failed", "cancelled"}


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_mcp_response(response: httpx.Response) -> dict[str, Any] | None:
    """Parse plain JSON or SSE (text/event-stream) JSON-RPC 2.0 responses."""
    content_type = (response.headers.get("content-type") or "").lower()
    body = response.text or ""

    if "text/event-stream" in content_type or body.lstrip().startswith(("data:", "event:", "id:", ":")):
        last_rpc: dict[str, Any] | None = None
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            payload_text = stripped[5:].strip()
            if not payload_text or payload_text == "[DONE]":
                continue
            obj = _parse_json_object(payload_text)
            if obj is not None and ("result" in obj or "error" in obj):
                last_rpc = obj
        if last_rpc is not None:
            return last_rpc

    return _parse_json_object(body)


def _extract_content_text(result: dict[str, Any]) -> str | None:
    content = result.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict) and first.get("text") is not None:
            return str(first["text"])
    return None


class McpRunner:
    name = "mcp"

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client

    def _sanitize(self, text: str) -> str:
        message = str(text or "")
        token = self.settings.mcp_token
        if token and token in message:
            message = message.replace(token, "[redacted]")
        return message

    def _quest_url(self, quest_id: str) -> str:
        from urllib.parse import quote
        return f"{self.settings.mcp_web_url.rstrip('/')}/world?quest={quote(str(quest_id), safe='')}"

    def _build_result(self, data: dict[str, Any]) -> dict[str, Any]:
        pr_url = data.get("pr_url")
        branch = data.get("branch")
        filename = self._sanitize(str(pr_url or branch or "Kalo quest"))

        summary_parts: list[str] = []
        if data.get("title"):
            summary_parts.append(str(data["title"]))
        if branch:
            summary_parts.append(f"Branch: {branch}")
        if pr_url:
            summary_parts.append(f"PR: {pr_url}")
        if not summary_parts:
            summary_parts.append("Completed in MCP runner.")

        return {
            "filename": filename,
            "code": self._sanitize(str(data.get("result") or "")),
            "explanation": self._sanitize(" | ".join(summary_parts)),
            "model": "mcp",
            "label": "mcp task result",
            "mock": False,
        }

    async def _call_mcp(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.settings.mcp_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }

        shared_client = self._client or http_client_context.get()
        if shared_client is not None:
            response = await shared_client.post(
                self.settings.mcp_url,
                headers=headers,
                json=payload,
                timeout=timeout,
            )
        else:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    self.settings.mcp_url,
                    headers=headers,
                    json=payload,
                    timeout=timeout,
                )

        rpc = _parse_mcp_response(response)
        if response.status_code >= 400:
            err_detail = f"MCP server returned HTTP {response.status_code}."
            if rpc and isinstance(rpc.get("error"), dict) and rpc["error"].get("message"):
                err_detail = str(rpc["error"]["message"])
            temporary = response.status_code >= 500 or response.status_code in TEMPORARY_HTTP_STATUSES
            error_type = _McpTemporaryError if temporary else _McpError
            raise error_type(self._sanitize(err_detail))

        if rpc is None:
            raise _McpError("MCP server returned an invalid response.")

        if "error" in rpc and rpc["error"] is not None:
            err = rpc["error"]
            message = err.get("message") if isinstance(err, dict) else str(err)
            raise _McpError(self._sanitize(str(message or "MCP server error.")))

        result = rpc.get("result")
        if not isinstance(result, dict):
            raise _McpError("MCP response is missing result data.")

        if result.get("isError"):
            text = _extract_content_text(result) or "MCP tool call failed."
            raise _McpError(self._sanitize(text))

        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured

        text = _extract_content_text(result)
        if text:
            parsed = _parse_json_object(text)
            if parsed is not None:
                return parsed

        raise _McpError("MCP response did not include structured content.")

    async def _recover_quest_by_title(self, title: str) -> str | None:
        try:
            listing = await self._call_mcp("list_quests", {})
        except Exception:
            return None
        quests = listing.get("quests")
        if not isinstance(quests, list):
            return None
        target = title.strip()
        for quest in quests:
            if not isinstance(quest, dict):
                continue
            q_title = str(quest.get("title") or "").strip()
            q_id = quest.get("id") or quest.get("quest_id")
            finished = str(quest.get("status") or "").strip().lower() in FINISHED_STATUSES
            if q_id and q_title == target and not finished:
                return str(q_id)
        return None

    async def start(self, task: dict[str, Any], brief: str) -> RunnerResult:
        if not self.settings.has_mcp_token or not self.settings.mcp_agent.strip():
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="not_connected",
                runner_ref=None,
                runner_url=None,
                result=None,
                error=NOT_CONNECTED_ERROR,
            )

        raw_text = str(task.get("text") or "")
        first_line = next((line.strip() for line in raw_text.splitlines() if line.strip()), "")
        marker = f" [{str(task.get('id') or 'kalo')[:40]}:{uuid.uuid4().hex}]"
        title = (first_line or "Kalo task")[:120 - len(marker)] + marker

        raw_limit = task.get("time_limit_minutes")
        try:
            limit_val = int(raw_limit) if raw_limit is not None else DEFAULT_TIME_LIMIT_MINUTES
        except (TypeError, ValueError):
            limit_val = DEFAULT_TIME_LIMIT_MINUTES
        time_limit_minutes = max(MIN_TIME_LIMIT_MINUTES, min(MAX_TIME_LIMIT_MINUTES, limit_val))

        args: dict[str, Any] = {
            "agent": self.settings.mcp_agent.strip(),
            "title": title,
            "brief": brief,
            "review": bool(task.get("high_risk") or task.get("risk_unknown")),
            "time_limit_minutes": time_limit_minutes,
        }
        repo = task.get("repo")
        if repo and str(repo).strip():
            args["repo"] = str(repo).strip()

        try:
            data = await self._call_mcp("create_quest", args)
        except httpx.TimeoutException:
            # Never blind-retry create_quest; check list_quests to avoid duplicates.
            recovered_id = await self._recover_quest_by_title(title)
            if recovered_id:
                return RunnerResult(
                    ok=True,
                    runner=self.name,
                    runner_status="todo",
                    runner_ref=recovered_id,
                    runner_url=self._quest_url(recovered_id),
                    result=None,
                )
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="not_connected",
                runner_ref=None,
                runner_url=None,
                result=None,
                error="Timed out waiting for Kalo to create the quest.",
            )
        except httpx.TransportError:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="not_connected",
                runner_ref=None,
                runner_url=None,
                result=None,
                error="MCP runner isn't running or could not be reached.",
            )
        except _McpError as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="failed",
                runner_ref=None,
                runner_url=None,
                result=None,
                error=self._sanitize(str(exc)),
            )
        except Exception as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="failed",
                runner_ref=None,
                runner_url=None,
                result=None,
                error=self._sanitize(str(exc)),
            )

        quest_id = data.get("quest_id") or data.get("id")
        if not quest_id:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="failed",
                runner_ref=None,
                runner_url=None,
                result=None,
                error="Kalo did not return a quest id.",
            )

        ref = str(quest_id)
        # Always build the configured local web URL.
        return RunnerResult(
            ok=True,
            runner=self.name,
            runner_status="todo",
            runner_ref=ref,
            runner_url=self._quest_url(ref),
            result=None,
        )

    async def cancel(self, ref: str) -> RunnerResult:
        if not self.settings.has_mcp_token:
            return RunnerResult(False, self.name, "not_connected", runner_ref=ref, error=NOT_CONNECTED_ERROR)
        try:
            await self._call_mcp("cancel_task", {"task": ref})
            result = await self.status(ref)
            if result.runner_status != "cancelled":
                return RunnerResult(False, self.name, result.runner_status, runner_ref=ref,
                                    runner_url=self._quest_url(ref), error="Cancellation is not confirmed. Check the MCP runner.")
            return RunnerResult(True, self.name, "cancelled", runner_ref=ref, runner_url=self._quest_url(ref))
        except Exception:
            return RunnerResult(False, self.name, "not_connected", runner_ref=ref,
                                runner_url=self._quest_url(ref), error="Could not confirm cancellation. Open the MCP runner to stop the task.")

    async def status(self, ref: str) -> RunnerResult:
        runner_url = self._quest_url(str(ref))
        if not self.settings.has_mcp_token:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="not_connected",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error=NOT_CONNECTED_ERROR,
            )

        try:
            data = await self._call_mcp("get_quest", {"quest": ref})
        except (httpx.TimeoutException, httpx.TransportError):
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="not_connected",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error="MCP runner is temporarily unreachable.",
            )
        except _McpTemporaryError as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="not_connected",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error=self._sanitize(str(exc)),
            )
        except _McpError as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="failed",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error=self._sanitize(str(exc)),
            )
        except Exception as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="failed",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error=self._sanitize(str(exc)),
            )

        raw_status = str(data.get("status") or "").strip().lower()
        if raw_status in {"todo", "planning", "in_progress"}:
            return RunnerResult(
                ok=True,
                runner=self.name,
                runner_status="working",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
            )
        if raw_status == "plan_review":
            return RunnerResult(
                ok=True,
                runner=self.name,
                runner_status="plan_review",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
            )
        if raw_status == "review":
            return RunnerResult(
                ok=True,
                runner=self.name,
                runner_status="review",
                runner_ref=ref,
                runner_url=runner_url,
                result=self._build_result(data),
            )
        if raw_status == "done":
            return RunnerResult(
                ok=True,
                runner=self.name,
                runner_status="done",
                runner_ref=ref,
                runner_url=runner_url,
                result=self._build_result(data),
            )
        if raw_status == "failed":
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="failed",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error=self._sanitize(str(data.get("error") or "Task failed in MCP runner.")),
            )
        if raw_status == "cancelled":
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="cancelled",
                runner_ref=ref,
                runner_url=runner_url,
                result=None,
                error="Task was cancelled in MCP runner.",
            )

        return RunnerResult(
            ok=True,
            runner=self.name,
            runner_status="working",
            runner_ref=ref,
            runner_url=runner_url,
            result=None,
        )
