"""DemoRunner: calls Sarvam coding model for a single-file code preview. Never executes code."""
from __future__ import annotations

import uuid
from typing import Any

from config import Settings, get_settings
from runners.base import RunnerResult
from sarvam.client import UsageHook

PREVIEW_LABEL = "code preview, not executed"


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
                error=preview.error or "Code preview failed.",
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
