"""Sarvam speech wrappers for Saaras STT and Bulbul TTS."""
from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from typing import Any

import httpx

from config import Settings, get_settings
from sarvam.client import UsageHook, is_mock, post_json_detailed, post_multipart

STT_PATH = "/speech-to-text"
STT_MODEL = "saaras:v4"
MAX_KEYTERMS = 50
MAX_KEYTERM_LEN = 64

TTS_PATH = "/text-to-speech"
TTS_MODEL = "bulbul:v4-flash"
TTS_DEFAULT_SPEAKER = "simran_en_customer"
# Sarvam advises a persona built for the language. Only ids listed in its docs belong here,
# because an unknown id is refused. Other languages use the default voice, which the docs also
# show speaking Tamil.
TTS_SPEAKERS_BY_LANG: dict[str, str] = {"hi-IN": "aparna_hi_customer"}
TTS_CODEC = "mp3"
TTS_MAX_CHARS = 2500

MOCK_TRANSCRIPT = (
    "[MOCK] Transcript: I would invalidate the cache entry on product updates "
    "and use a short TTL as a safety net."
)
# Valid minimal MPEG-1 Layer III 128kbps 44.1kHz silent frame (417 bytes).
_MOCK_MP3_BYTES = b"\xff\xfb\x90\x64" + b"\x00" * 413


@dataclass(frozen=True)
class TranscribeResult:
    text: str
    language_code: str | None = None
    ok: bool = True
    error: str | None = None
    mock: bool = False


@dataclass(frozen=True)
class SpeakResult:
    audio_bytes: bytes | None
    content_type: str = "audio/mpeg"
    ok: bool = True
    error: str | None = None
    mock: bool = False


def _clean_keyterms(keyterms: list[str] | None) -> list[str]:
    if not keyterms:
        return []
    cleaned: list[str] = []
    for raw in keyterms:
        term = str(raw).strip()[:MAX_KEYTERM_LEN]
        if term:
            cleaned.append(term)
        if len(cleaned) >= MAX_KEYTERMS:
            break
    return cleaned


async def transcribe_audio(
    file_bytes: bytes,
    filename: str,
    *,
    content_type: str = "audio/webm",
    mode: str = "transcribe",
    language_code: str | None = None,
    keyterms: list[str] | None = None,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> TranscribeResult:
    cfg = settings or get_settings()
    if is_mock(cfg):
        return TranscribeResult(
            text=MOCK_TRANSCRIPT,
            language_code="en-IN",
            ok=True,
            error=None,
            mock=True,
        )

    if not file_bytes:
        return TranscribeResult(text="", language_code=None, ok=False, error="empty_audio", mock=False)

    stt_mode = "codemix" if mode == "codemix" else "transcribe"
    form_data: dict[str, str] = {
        "model": STT_MODEL,
        "mode": stt_mode,
    }
    if language_code and language_code.strip():
        form_data["language_code"] = language_code.strip()
    cleaned_terms = _clean_keyterms(keyterms)
    if cleaned_terms:
        form_data["keyterms"] = json.dumps(cleaned_terms)

    safe_filename = filename.strip() or "audio.webm"
    files = {"file": (safe_filename, file_bytes, content_type or "audio/webm")}

    data, err = await post_multipart(
        STT_PATH,
        files=files,
        data=form_data,
        timeout=cfg.stt_timeout,
        product="saaras",
        model=STT_MODEL,
        retry=True,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )
    if data is None:
        return TranscribeResult(
            text="",
            language_code=None,
            ok=False,
            error=err or "stt_failed",
            mock=False,
        )

    raw_text = data.get("transcript")
    if not isinstance(raw_text, str):
        raw_text = data.get("text")
    if not isinstance(raw_text, str):
        return TranscribeResult(
            text="",
            language_code=None,
            ok=False,
            error="missing_transcript",
            mock=False,
        )

    lang = data.get("language_code")
    language_code = lang if isinstance(lang, str) and lang.strip() else None
    return TranscribeResult(
        text=raw_text.strip(),
        language_code=language_code,
        ok=True,
        error=None,
        mock=False,
    )


def _should_retry_target_language(status_code: int | None, error_body: str) -> bool:
    if status_code not in {400, 422}:
        return False
    low = error_body.lower()
    return "language_code" in low


def _decode_first_audio(data: dict[str, Any]) -> tuple[bytes | None, str | None]:
    audios = data.get("audios")
    if not isinstance(audios, list) or not audios:
        return None, "missing_audio"
    first = audios[0]
    if not isinstance(first, str) or not first.strip():
        return None, "invalid_audio_entry"
    try:
        audio_bytes = base64.b64decode(first, validate=True)
    except (binascii.Error, ValueError):
        return None, "invalid_audio_base64"
    if not audio_bytes:
        return None, "empty_audio_output"
    return audio_bytes, None


async def speak_text(
    text: str,
    *,
    language_code: str = "en-IN",
    speaker: str | None = None,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> SpeakResult:
    cfg = settings or get_settings()
    if is_mock(cfg):
        return SpeakResult(
            audio_bytes=_MOCK_MP3_BYTES,
            content_type="audio/mpeg",
            ok=True,
            error=None,
            mock=True,
        )

    capped_text = (text or "").strip()[:TTS_MAX_CHARS]
    if not capped_text:
        return SpeakResult(audio_bytes=None, ok=False, error="empty_text", mock=False)

    lang = (language_code or "en-IN").strip()
    payload: dict[str, Any] = {
        "model": TTS_MODEL,
        "speaker": (speaker or TTS_SPEAKERS_BY_LANG.get(lang, TTS_DEFAULT_SPEAKER)).strip(),
        "language_code": lang,
        "output_audio_codec": TTS_CODEC,
        "text": capped_text,
    }

    data, err, status_code, err_body = await post_json_detailed(
        TTS_PATH,
        payload,
        timeout=cfg.tts_timeout,
        product="bulbul",
        model=TTS_MODEL,
        retry=True,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )

    if data is None and _should_retry_target_language(status_code, err_body):
        fallback_payload = dict(payload)
        fallback_payload.pop("language_code", None)
        fallback_payload["target_language_code"] = lang
        data, err, _status2, _body2 = await post_json_detailed(
            TTS_PATH,
            fallback_payload,
            timeout=cfg.tts_timeout,
            product="bulbul",
            model=TTS_MODEL,
            retry=True,
            settings=cfg,
            client=client,
            usage_hook=usage_hook,
        )

    if data is None:
        return SpeakResult(
            audio_bytes=None,
            ok=False,
            error=err or "tts_failed",
            mock=False,
        )

    audio_bytes, decode_err = _decode_first_audio(data)
    if audio_bytes is None:
        return SpeakResult(
            audio_bytes=None,
            ok=False,
            error=decode_err,
            mock=False,
        )

    return SpeakResult(
        audio_bytes=audio_bytes,
        content_type="audio/mpeg",
        ok=True,
        error=None,
        mock=False,
    )
