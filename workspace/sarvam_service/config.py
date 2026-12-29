from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

DEFAULT_TTS_LANGUAGES = (
    "en-IN",
    "hi-IN",
    "bn-IN",
    "ta-IN",
    "te-IN",
    "kn-IN",
    "ml-IN",
    "mr-IN",
    "gu-IN",
    "pa-IN",
    "od-IN",
)

DEFAULT_STT_LANGUAGES = (
    "en-IN",
    "hi-IN",
    "bn-IN",
    "ta-IN",
    "te-IN",
    "kn-IN",
    "ml-IN",
    "mr-IN",
    "gu-IN",
    "pa-IN",
    "od-IN",
    "as-IN",
    "ur-IN",
    "ne-IN",
    "kok-IN",
    "ks-IN",
    "sd-IN",
    "sa-IN",
    "sat-IN",
    "mni-IN",
    "brx-IN",
    "mai-IN",
    "doi-IN",
    "unknown",
)


def _csv_tuple(raw: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return default
    items = tuple(part.strip() for part in raw.split(",") if part.strip())
    return items or default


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
    stt_model: str = "saaras:v4"
    stt_max_upload_bytes: int = 10 * 1024 * 1024
    stt_max_duration_seconds: float = 30.0
    stt_supported_languages: tuple[str, ...] = DEFAULT_STT_LANGUAGES
    tts_model: str = "bulbul:v4-flash"
    tts_speaker: str = "simran_en_customer"
    tts_codec: str = "mp3"
    tts_sample_rate: int = 22050
    tts_timeout_seconds: float = 15.0
    tts_max_chars: int = 2500
    tts_segment_max_chars: int = 450
    tts_default_language: str = "en-IN"
    tts_supported_languages: tuple[str, ...] = DEFAULT_TTS_LANGUAGES
    speech_concurrency_limit: int = 4
    speech_user_rate_limit_per_minute: int = 60
    speech_transcript_ttl_seconds: int = 900
    github_token: str = ""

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
        stt_model=os.getenv("STT_MODEL", "saaras:v4").strip() or "saaras:v4",
        stt_max_upload_bytes=max(1024, int(os.getenv("STT_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))),
        stt_max_duration_seconds=max(1.0, float(os.getenv("STT_MAX_DURATION_SECONDS", "30.0"))),
        stt_supported_languages=_csv_tuple(os.getenv("STT_SUPPORTED_LANGUAGES"), DEFAULT_STT_LANGUAGES),
        tts_model=os.getenv("TTS_MODEL", "bulbul:v4-flash").strip() or "bulbul:v4-flash",
        tts_speaker=os.getenv("TTS_SPEAKER", "simran_en_customer").strip() or "simran_en_customer",
        tts_codec=os.getenv("TTS_CODEC", "mp3").strip().lower() or "mp3",
        tts_sample_rate=int(os.getenv("TTS_SAMPLE_RATE", "22050")),
        tts_timeout_seconds=max(1.0, float(os.getenv("TTS_TIMEOUT_SECONDS", "15.0"))),
        tts_max_chars=max(100, int(os.getenv("TTS_MAX_CHARS", "2500"))),
        tts_segment_max_chars=max(80, int(os.getenv("TTS_SEGMENT_MAX_CHARS", "450"))),
        tts_default_language=os.getenv("TTS_DEFAULT_LANGUAGE", "en-IN").strip() or "en-IN",
        tts_supported_languages=_csv_tuple(os.getenv("TTS_SUPPORTED_LANGUAGES"), DEFAULT_TTS_LANGUAGES),
        speech_concurrency_limit=max(1, int(os.getenv("SPEECH_CONCURRENCY_LIMIT", "4"))),
        speech_user_rate_limit_per_minute=max(1, int(os.getenv("SPEECH_USER_RATE_LIMIT_PER_MINUTE", "60"))),
        speech_transcript_ttl_seconds=max(60, int(os.getenv("SPEECH_TRANSCRIPT_TTL_SECONDS", "900"))),
        github_token=os.getenv("GITHUB_TOKEN", "").strip(),
    )
