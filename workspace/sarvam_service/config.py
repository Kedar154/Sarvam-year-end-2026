from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")


@dataclass(frozen=True)
class Settings:
    sarvam_api_key: str
    sarvam_base_url: str
    loka_rust_api_url: str
    port: int
    enable_auto_teach_intercept: bool
    prism_timeout_seconds: float
    saaras_timeout_seconds: float
    prism_min_probability: float
    skill_store_path: Path
    enable_structured_lead: bool = False
    teaching_model: str = "sarvam-105b"
    teaching_timeout_seconds: float = 45.0

    @property
    def has_api_key(self) -> bool:
        key = self.sarvam_api_key.strip()
        return bool(key) and key != "your_sarvam_api_key_here"


def get_settings() -> Settings:
    base_dir = Path(__file__).resolve().parent
    raw_store = os.getenv("SKILL_STORE_PATH", str(base_dir / "data" / "skills.json"))
    store_path = Path(raw_store)
    if not store_path.is_absolute():
        store_path = (base_dir / store_path).resolve()

    auto_intercept = os.getenv("ENABLE_AUTO_TEACH_INTERCEPT", "true").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )

    return Settings(
        sarvam_api_key=os.getenv("SARVAM_API_KEY", "").strip(),
        sarvam_base_url=os.getenv("SARVAM_BASE_URL", "https://api.sarvam.ai").rstrip("/"),
        loka_rust_api_url=os.getenv("LOKA_RUST_API_URL", "http://127.0.0.1:8082").rstrip("/"),
        port=int(os.getenv("SARVAM_SERVICE_PORT", "8081")),
        enable_auto_teach_intercept=auto_intercept,
        prism_timeout_seconds=float(os.getenv("PRISM_TIMEOUT_SECONDS", "5.0")),
        saaras_timeout_seconds=float(os.getenv("SAARAS_TIMEOUT_SECONDS", "12.0")),
        prism_min_probability=float(os.getenv("PRISM_MIN_PROBABILITY", "0.55")),
        skill_store_path=store_path,
        enable_structured_lead=os.getenv("ENABLE_STRUCTURED_LEAD", "true").lower() not in ("0", "false", "no", "off"),
        teaching_model=os.getenv("TEACHING_MODEL", "sarvam-105b"),
        teaching_timeout_seconds=float(os.getenv("TEACHING_TIMEOUT_SECONDS", "45")),
    )
