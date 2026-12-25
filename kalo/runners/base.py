"""Runner interface shared by DemoRunner and LokaRunner."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class RunnerResult:
    ok: bool
    runner: str
    runner_status: str
    runner_ref: str | None = None
    runner_url: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


class Runner(Protocol):
    name: str

    async def start(self, task: dict[str, Any], brief: str) -> RunnerResult:
        ...

    async def status(self, ref: str) -> RunnerResult:
        ...
