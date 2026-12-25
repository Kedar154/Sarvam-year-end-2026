"""LokaRunner stub for speed mode (returns not_connected)."""
from __future__ import annotations

from typing import Any

from config import Settings, get_settings
from runners.base import RunnerResult

NOT_CONNECTED_ERROR = "Loka runner is not connected"


class LokaRunner:
    name = "loka"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def start(self, task: dict[str, Any], brief: str) -> RunnerResult:
        return RunnerResult(
            ok=False,
            runner=self.name,
            runner_status="not_connected",
            runner_ref=None,
            runner_url=None,
            result=None,
            error=NOT_CONNECTED_ERROR,
        )

    async def status(self, ref: str) -> RunnerResult:
        return RunnerResult(
            ok=False,
            runner=self.name,
            runner_status="not_connected",
            runner_ref=ref,
            runner_url=None,
            result=None,
            error=NOT_CONNECTED_ERROR,
        )
