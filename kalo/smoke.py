"""Live smoke test for Kalo's Sarvam API integrations.

Calls Prism, Sarvam 105B, coding model, Bulbul -> Saaras roundtrip, and Document AI.
Never prints or logs SARVAM_API_KEY.
"""
from __future__ import annotations

import asyncio
import os
import struct
import time
import zlib

from config import get_settings
from sarvam.chat import generate_code_preview, generate_level_question
from sarvam.dictate import dictate_task
from sarvam.docs import parse_document
from sarvam.prism import tag_and_risk
from sarvam.speech import speak_text, transcribe_audio
from sarvam.translate import translate_text

_FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "C": (".####", "#....", "#....", "#....", "#....", "#....", ".####"),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "0": (".###.", "#..##", "#.#.#", "#.#.#", "##..#", "#...#", ".###."),
    "2": (".###.", "#...#", "....#", "..##.", ".#...", "#....", "#####"),
    "6": (".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."),
    " ": (".....", ".....", ".....", ".....", ".....", ".....", "....."),
}


def _make_text_png(text: str = "KALO CACHE 2026", scale: int = 8, padding: int = 32) -> bytes:
    """Render readable black uppercase/digit text on white background as a valid RGB PNG."""
    upper = text.upper()
    glyph_w, glyph_h, gap = 5, 7, 2
    chars = [ch for ch in upper if ch in _FONT_5X7]
    if not chars:
        chars = ["K"]

    width = padding * 2 + (len(chars) * (glyph_w + gap) - gap) * scale
    height = padding * 2 + glyph_h * scale
    pixels = bytearray([255] * (width * height * 3))

    for ci, ch in enumerate(chars):
        glyph = _FONT_5X7[ch]
        ox = padding + ci * (glyph_w + gap) * scale
        for ry, row in enumerate(glyph):
            for rx, cell in enumerate(row):
                if cell != "#":
                    continue
                for sy in range(scale):
                    py = padding + ry * scale + sy
                    row_off = py * width * 3
                    for sx in range(scale):
                        px = ox + rx * scale + sx
                        off = row_off + px * 3
                        pixels[off] = 0
                        pixels[off + 1] = 0
                        pixels[off + 2] = 0

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    stride = width * 3
    raw_rows = b"".join(b"\x00" + bytes(pixels[y * stride : (y + 1) * stride]) for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw_rows))
        + _chunk(b"IEND", b"")
    )


async def _run_smoke() -> int:
    os.environ["KALO_MOCK"] = "0"
    os.environ["KALO_MOCK_PRISM_FAIL"] = "0"
    cfg = get_settings(reload_env=True)
    if not cfg.has_sarvam_key:
        print("SARVAM_API_KEY is missing.")
        print("Add SARVAM_API_KEY=... to kalo/.env and run `python smoke.py` again.")
        return 1

    failures = 0

    def record(name: str, ok: bool, ms: int, detail: str = "") -> None:
        nonlocal failures
        status = "OK" if ok else "FAIL"
        suffix = f" ({detail})" if detail else ""
        print(f"{name:<18} {status:<5} {ms:>6} ms{suffix}")
        if not ok:
            failures += 1

    # 1. Prism
    t0 = time.monotonic()
    prism_res = await tag_and_risk("Add a cache to the product list endpoint", settings=cfg)
    ms = int((time.monotonic() - t0) * 1000)
    record(
        "prism",
        prism_res.ok,
        ms,
        f"skill={prism_res.skill}, p={prism_res.tag_probability}" if prism_res.ok else (prism_res.error or "error"),
    )

    # 2. Sarvam 105B
    t0 = time.monotonic()
    q_res = await generate_level_question(
        "caching",
        "Add a cache to the product list endpoint",
        settings=cfg,
    )
    ms = int((time.monotonic() - t0) * 1000)
    ok_105b = not q_res.fallback and not q_res.mock and bool(q_res.question)
    record(
        "sarvam-105b",
        ok_105b,
        ms,
        "live_json" if ok_105b else "fallback_used",
    )

    # 3. Coding model
    t0 = time.monotonic()
    code_res = await generate_code_preview(
        "Add a TTL cache class",
        "Write a small TTLCache class with get_or_load and invalidate methods.",
        settings=cfg,
    )
    ms = int((time.monotonic() - t0) * 1000)
    record(
        "coding-model",
        code_res.ok,
        ms,
        f"model={code_res.model}, file={code_res.filename}" if code_res.ok else (code_res.error or "error"),
    )

    # 4. Bulbul TTS
    t0 = time.monotonic()
    tts_res = await speak_text(
        "Invalidate the cache entry after updating a product.",
        language_code="en-IN",
        settings=cfg,
    )
    ms = int((time.monotonic() - t0) * 1000)
    record(
        "bulbul-tts",
        tts_res.ok and bool(tts_res.audio_bytes),
        ms,
        f"bytes={len(tts_res.audio_bytes or b'')}" if tts_res.ok else (tts_res.error or "error"),
    )

    # 5. Saaras STT using Bulbul output bytes
    if tts_res.ok and tts_res.audio_bytes:
        t0 = time.monotonic()
        stt_res = await transcribe_audio(
            tts_res.audio_bytes,
            "smoke_roundtrip.mp3",
            content_type="audio/mpeg",
            mode="transcribe",
            settings=cfg,
        )
        ms = int((time.monotonic() - t0) * 1000)
        record(
            "saaras-stt",
            stt_res.ok and bool(stt_res.text),
            ms,
            f"lang={stt_res.language_code}, chars={len(stt_res.text)}" if stt_res.ok else (stt_res.error or "error"),
        )
    else:
        record("saaras-stt", False, 0, "skipped_no_tts_audio")

    # 6. Document AI using readable bitmap-font text PNG
    expected_words = ("kalo", "cache")
    png_bytes = _make_text_png("KALO CACHE 2026")
    t0 = time.monotonic()
    doc_res = await parse_document(
        png_bytes,
        "smoke_text.png",
        content_type="image/png",
        language="en-IN",
        settings=cfg,
    )
    ms = int((time.monotonic() - t0) * 1000)
    text_low = (doc_res.text or "").lower()
    matched = [w for w in expected_words if w in text_low]
    doc_ok = doc_res.ok and bool(doc_res.text.strip()) and len(matched) == len(expected_words)
    if not doc_res.ok:
        detail = doc_res.error or "error"
    elif doc_ok:
        detail = f"chars={len(doc_res.text)}, matched={','.join(matched)}"
    else:
        snippet = " ".join((doc_res.text or "").split())[:60]
        detail = f"missing_expected_text chars={len(doc_res.text)} matched={','.join(matched) or 'none'} text={snippet!r}"
    record("doc-ai", doc_ok, ms, detail)

    # 7. Mayura translation (English -> Hindi)
    t0 = time.monotonic()
    tr_res = await translate_text(
        "Why should a cache expire old product entries?",
        "hi-IN",
        settings=cfg,
    )
    ms = int((time.monotonic() - t0) * 1000)
    tr_ok = tr_res.ok and tr_res.fallback_reason is None and tr_res.text != "Why should a cache expire old product entries?"
    record("mayura", tr_ok, ms, f"chars={len(tr_res.text)}" if tr_ok else (tr_res.fallback_reason or "unchanged"))

    # 8. Dictate v2 (clip -> task + deadline_phrase using Bulbul output)
    if tts_res.ok and tts_res.audio_bytes:
        t0 = time.monotonic()
        dc_res = await dictate_task(
            tts_res.audio_bytes,
            "smoke_dictate.mp3",
            content_type="audio/mpeg",
            tz_name="Asia/Kolkata",
            settings=cfg,
        )
        ms = int((time.monotonic() - t0) * 1000)
        dc_ok = dc_res.ok and bool(dc_res.task_text)
        record(
            "dictate",
            dc_ok,
            ms,
            f"lang={dc_res.language_code}, degraded={dc_res.degraded}, chars={len(dc_res.task_text)}"
            if dc_ok
            else (dc_res.error or "empty_output"),
        )
    else:
        record("dictate", False, 0, "skipped_no_tts_audio")

    return 1 if failures else 0


def main() -> int:
    return asyncio.run(_run_smoke())


if __name__ == "__main__":
    raise SystemExit(main())
