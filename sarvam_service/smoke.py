"""Live smoke test: runs 1 real Sarvam Prism call + 1 real Saaras v4 STT call."""

from __future__ import annotations

import asyncio
import io
import math
import struct
import sys
import wave
from pathlib import Path

from config import get_settings
from sarvam_client import SarvamClient


def generate_test_wav(duration_seconds: float = 1.0, sample_rate: int = 16000) -> bytes:
    """Create a tiny valid 16kHz mono WAV clip if no sample audio file is passed."""
    buf = io.BytesIO()
    n_frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(1200 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


async def main() -> None:
    settings = get_settings()
    if not settings.has_api_key:
        print("ERROR: Set SARVAM_API_KEY in sarvam_service/.env before running smoke.py")
        sys.exit(1)

    client = SarvamClient(settings)

    print("1/3 Testing Sarvam Prism (mode decision)...")
    mode_res = await client.decide_teaching_mode(
        {
            "task_description": "Implement JWT refresh token rotation in Rust",
            "topic": "oauth_jwt_security",
            "skill_level": 25,
            "skill_confidence": 0.25,
            "familiarity": "low",
            "times_worked_on": 1,
            "risk_score": 0.30,
            "task_type": "personal",
            "deadline_hours": 72.0,
        }
    )
    print(f"    OK ({mode_res['latency_ms']} ms): choice={mode_res['choice']} probs={mode_res['probabilities']}")

    print("2/3 Testing Sarvam Prism (skill reassessment score)...")
    score_res = await client.score_skill_evidence(
        topic="oauth_jwt_security",
        task_description="Design JWT refresh token rotation",
        evidence_text=(
            "Store refresh token hashes in Postgres with a family_id. Rotate on every refresh; "
            "if an already-rotated token is reused, revoke the entire token family and force re-login."
        ),
    )
    print(
        f"    OK ({score_res['latency_ms']} ms): assessed_skill={score_res['assessed_skill']} "
        f"probs={score_res['probabilities']}"
    )

    print("3/3 Testing Sarvam Saaras v4 (speech-to-text)...")
    if len(sys.argv) > 1 and Path(sys.argv[1]).exists():
        audio_path = Path(sys.argv[1])
        audio_bytes = audio_path.read_bytes()
        filename = audio_path.name
    else:
        audio_bytes = generate_test_wav()
        filename = "tone_test.wav"
        print("    (No WAV path passed; sending a 1s synthetic WAV to verify endpoint auth/connectivity)")

    stt_res = await client.transcribe_audio(
        audio_bytes=audio_bytes,
        filename=filename,
        mode="transcribe",
        language="en-IN",
    )
    print(f"    OK ({stt_res['latency_ms']} ms): transcript={stt_res['text']!r} lang={stt_res['language_code']}")


if __name__ == "__main__":
    asyncio.run(main())
