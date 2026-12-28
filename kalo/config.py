"""Environment configuration and timeouts for Kalo."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

KALO_DIR = Path(__file__).resolve().parent
ENV_PATH = KALO_DIR / ".env"

PRISM_TIMEOUT = 5.0
COACH_TIMEOUT = 20.0
CODE_TIMEOUT = 80.0
CODE_TOTAL_BUDGET = 130.0  # all tries together, below the 180 s limit for a stuck task
STT_TIMEOUT = 12.0
TTS_TIMEOUT = 15.0
DOC_TIMEOUT = 60.0


def _as_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    sarvam_api_key: str = field(default="", repr=False)
    sarvam_base_url: str = "https://api.sarvam.ai"
    coding_model: str = "deepseekv4.1-flash-1017"
    coding_model_final: str = "glm5.3"  # second choice when coding_model fails
    coach_model: str = "sarvam-105b"
    runner: str = "demo"
    mcp_url: str = "http://127.0.0.1:8081/mcp"
    mcp_token: str = field(default="", repr=False)
    mcp_agent: str = ""
    mcp_web_url: str = "http://localhost:3000"
    kalo_db: str = "kalo.db"
    kalo_public: bool = False
    kalo_mock: bool = False
    kalo_mock_prism_fail: bool = False
    trusted_proxy_hops: int = 0
    port: int = 8090
    prism_timeout: float = PRISM_TIMEOUT
    coach_timeout: float = COACH_TIMEOUT
    code_timeout: float = CODE_TIMEOUT
    stt_timeout: float = STT_TIMEOUT
    tts_timeout: float = TTS_TIMEOUT
    doc_timeout: float = DOC_TIMEOUT

    @property
    def has_sarvam_key(self) -> bool:
        return bool(self.sarvam_api_key.strip())

    @property
    def has_mcp_token(self) -> bool:
        return bool(self.mcp_token.strip())

    def public_status(self) -> dict[str, object]:
        return {
            "has_sarvam_key": self.has_sarvam_key,
            "has_mcp_token": self.has_mcp_token,
            "runner": self.runner,
            "kalo_public": self.kalo_public,
            "mock": self.kalo_mock,
            "coding_model": self.coding_model,
            "coach_model": self.coach_model,
            "port": self.port,
        }


def get_settings(*, reload_env: bool = False) -> Settings:
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=reload_env)

    kalo_public = _as_bool(os.getenv("KALO_PUBLIC", "0"))
    kalo_mock = _as_bool(os.getenv("KALO_MOCK", "0"))
    kalo_mock_prism_fail = _as_bool(os.getenv("KALO_MOCK_PRISM_FAIL", "0"))

    raw_runner = (os.getenv("RUNNER") or "").strip().lower()
    if kalo_public or not raw_runner:
        runner = "demo"
    elif raw_runner in {"mcp", "demo"}:
        runner = raw_runner
    else:
        runner = "demo"

    raw_port = (os.getenv("PORT") or "8090").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 8090

    try:
        proxy_hops = max(0, int((os.getenv("KALO_PROXY_HOPS") or "0").strip()))
    except ValueError:
        proxy_hops = 0

    return Settings(
        sarvam_api_key=(os.getenv("SARVAM_API_KEY") or "").strip(),
        sarvam_base_url=(os.getenv("SARVAM_BASE_URL") or "https://api.sarvam.ai").strip().rstrip("/"),
        coding_model=(os.getenv("CODING_MODEL") or "deepseekv4.1-flash-1017").strip(),
        coding_model_final=(os.getenv("CODING_MODEL_FINAL") or "glm5.3").strip(),
        coach_model=(os.getenv("COACH_MODEL") or "sarvam-105b").strip(),
        runner=runner,
        mcp_url=(os.getenv("MCP_URL") or "http://127.0.0.1:8081/mcp").strip(),
        mcp_token=(os.getenv("MCP_TOKEN") or "").strip(),
        mcp_agent=(os.getenv("MCP_AGENT") or "").strip(),
        mcp_web_url=(os.getenv("MCP_WEB_URL") or "http://localhost:3000").strip().rstrip("/"),
        kalo_db=(os.getenv("KALO_DB") or "kalo.db").strip(),
        kalo_public=kalo_public,
        kalo_mock=kalo_mock,
        kalo_mock_prism_fail=kalo_mock_prism_fail,
        trusted_proxy_hops=proxy_hops,
        port=port,
    )
