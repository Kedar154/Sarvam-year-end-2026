"""Runner factory."""
from __future__ import annotations

from config import Settings, get_settings
from runners.base import Runner, RunnerResult
from runners.demo import DemoRunner
from runners.mcp import McpRunner
from sarvam.client import UsageHook


def get_runner(settings: Settings | None = None, *, usage_hook: UsageHook | None = None) -> Runner:
    cfg = settings or get_settings()
    if cfg.kalo_public or cfg.runner != "mcp":
        return DemoRunner(settings=cfg, usage_hook=usage_hook)
    return McpRunner(settings=cfg)


__all__ = ["DemoRunner", "McpRunner", "Runner", "RunnerResult", "get_runner"]
