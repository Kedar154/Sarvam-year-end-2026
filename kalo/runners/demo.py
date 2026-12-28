"""DemoRunner: calls Sarvam coding model for a single-file code preview. Never executes code."""
from __future__ import annotations

import uuid
from typing import Any

from config import Settings, get_settings
from runners.base import RunnerResult
from sarvam.client import UsageHook

PREVIEW_LABEL = "code preview, not executed"


_ERROR_MESSAGES = {
    "missing_api_key": "Kalo has no Sarvam API key yet. Add SARVAM_API_KEY to kalo/.env, then retry.",
    "timeout": "The coding model took too long. Please retry.",
    "http_401": "Sarvam rejected the API key. Check SARVAM_API_KEY, then retry.",
    "http_403": "Sarvam rejected the API key. Check SARVAM_API_KEY, then retry.",
    "http_402": "The Sarvam account is out of credits. Add credits, then retry.",
    "http_429": "Sarvam is getting too many requests right now. Wait a minute, then retry.",
}


def friendly_error(code: str | None) -> str:
    """Turn an internal error code into a sentence a person can act on."""
    raw = (code or "").strip()
    if raw in _ERROR_MESSAGES:
        return _ERROR_MESSAGES[raw]
    if raw.startswith("http_5") or raw.startswith("transport_error"):
        return "Sarvam could not be reached. Please retry in a moment."
    if raw in {"", "empty_content", "invalid_json", "schema_validation_failed", "code_preview_failed"}:
        return "The coding model did not return usable code. Please retry."
    return f"Code preview failed ({raw}). Please retry."


class DemoRunner:
    name = "demo"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        usage_hook: UsageHook | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.usage_hook = usage_hook

    async def start(self, task: dict[str, Any], brief: str) -> RunnerResult:
        ref = f"demo_{uuid.uuid4().hex[:10]}"
        task_text = str(task.get("text") or "")
        try:
            from sarvam import chat as sarvam_chat
        except Exception as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="error",
                runner_ref=ref,
                result=None,
                error=f"Code preview module unavailable: {type(exc).__name__}",
            )

        try:
            preview = await sarvam_chat.generate_code_preview(
                task_text,
                brief,
                settings=self.settings,
                usage_hook=self.usage_hook,
            )
        except Exception as exc:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="error",
                runner_ref=ref,
                result=None,
                error=f"Code preview failed: {type(exc).__name__}",
            )

        if not preview.ok:
            return RunnerResult(
                ok=False,
                runner=self.name,
                runner_status="error",
                runner_ref=ref,
                result=None,
                error=friendly_error(preview.error),
            )

        return RunnerResult(
            ok=True,
            runner=self.name,
            runner_status="completed",
            runner_ref=ref,
            runner_url=None,
            result={
                "filename": preview.filename,
                "code": preview.code,
                "explanation": preview.explanation,
                "model": preview.model,
                "label": PREVIEW_LABEL,
                "mock": bool(preview.mock),
            },
            error=None,
        )

    async def status(self, ref: str) -> RunnerResult:
        return RunnerResult(
            ok=True,
            runner=self.name,
            runner_status="completed",
            runner_ref=ref,
            runner_url=None,
            result=None,
            error=None,
        )
