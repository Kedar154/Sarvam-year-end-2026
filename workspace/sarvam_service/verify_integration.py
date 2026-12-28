"""
End-to-end integration checker for the Loka + Sarvam Python layer.
Run this after starting the Python layer (port 8081) and optionally Loka Rust (port 8082):

    python verify_integration.py
"""

from __future__ import annotations

import base64
import io
import math
import struct
import sys
import wave

import httpx

BASE_URL = "http://127.0.0.1:8081"


def _make_wav_bytes(duration_seconds: float = 0.8, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(1000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def main() -> None:
    base = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else BASE_URL
    print(f"Checking Loka x Sarvam Python layer at {base} ...\n")

    with httpx.Client(base_url=base, timeout=15.0) as client:
        # 1. Health check
        try:
            r = client.get("/api/sarvam/health")
            r.raise_for_status()
        except Exception as exc:
            print(f"[FAIL] Python layer not reachable at {base}: {exc}")
            print("       Start it first with: uvicorn main:app --host 127.0.0.1 --port 8081")
            sys.exit(1)

        health = r.json()
        has_key = health.get("sarvam_api_key_configured", False)
        rust_url = health.get("loka_rust_api_url")
        print(f"[OK]   1. Python layer alive | SARVAM_API_KEY configured={has_key} | Rust target={rust_url}")

        # 2. Check if Rust backend is reachable behind Python
        try:
            rust_check = httpx.get(f"{rust_url}/", timeout=2.0)
            print(f"[OK]   2. Loka Rust backend reachable at {rust_url} (HTTP {rust_check.status_code})")
        except Exception:
            print(f"[WARN] 2. Loka Rust backend not running at {rust_url} yet (start Rust with PORT=8082 when ready)")

        # 3. Check Prism 4-factor mode switch (same task: relaxed vs urgent)
        r_teach = client.post(
            "/api/sarvam/teach/decide",
            json={
                "user_id": "integration_check",
                "task_description": "Implement token bucket rate limiting in Rust",
                "topic": "rate_limiting",
                "skill_level": 22,
                "familiarity": "low",
                "risk_score": 0.25,
                "task_type": "personal",
                "deadline_hours": 72,
            },
        )
        r_teach.raise_for_status()
        d_teach = r_teach.json()

        r_urgent = client.post(
            "/api/sarvam/teach/decide",
            json={
                "user_id": "integration_check",
                "task_description": "Implement token bucket rate limiting in Rust",
                "topic": "rate_limiting",
                "skill_level": 22,
                "familiarity": "low",
                "risk_score": 0.92,
                "task_type": "production",
                "deadline_hours": 1.0,
            },
        )
        r_urgent.raise_for_status()
        d_urgent = r_urgent.json()
        print(
            f"[OK]   3. Prism 4-factor mode switch: "
            f"relaxed -> {d_teach['mode']} ({d_teach['assessment_source']}) | "
            f"urgent -> {d_urgent['mode']} ({d_urgent['assessment_source']})"
        )

        # 4. Check skill seed (low confidence) + reassessment confidence increase
        client.post(
            "/api/sarvam/skills/seed",
            json={
                "user_id": "integration_check",
                "company_work_summary": "Frontend React work, new to Rust middleware.",
                "personal_work_summary": "Small CLI scripts.",
                "topics": [{"topic": "rate_limiting", "initial_skill": 30.0, "times_worked_on": 1}],
            },
        ).raise_for_status()

        r_re = client.post(
            "/api/sarvam/skills/reassess",
            json={
                "user_id": "integration_check",
                "topic": "rate_limiting",
                "user_input": "I think we just count requests in a map and block if too many.",
                "override_assessed_skill": None if has_key else 32.0,
            },
        )
        r_re.raise_for_status()
        d_re = r_re.json()
        print(
            f"[OK]   4. Skill & confidence loop: X={d_re['previous_skill']} -> Y={d_re['assessed_skill_y']} | "
            f"confidence {d_re['previous_confidence']} -> {d_re['new_confidence']} ({d_re['confidence_direction']}, {d_re['assessment_source']})"
        )

        # 5. Check Loka dictation status + Saaras v4 adapter
        r_dict = client.get("/api/world/dictation")
        r_dict.raise_for_status()
        print(f"[OK]   5. Loka dictation route (/api/world/dictation): {r_dict.json()}")

        if has_key:
            b64_wav = base64.b64encode(_make_wav_bytes()).decode("ascii")
            r_stt = client.post(
                "/api/world/dictation/transcribe",
                json={"audio": b64_wav, "language": "en", "before": "", "after": ""},
            )
            if r_stt.status_code == 200:
                print(f"[OK]   6. Live Saaras v4 dictation adapter: {r_stt.json()}")
            else:
                print(f"[WARN] 6. Saaras v4 returned HTTP {r_stt.status_code}: {r_stt.text[:200]}")
        else:
            print("[SKIP] 6. Skipped live Saaras v4 call because SARVAM_API_KEY is not set in .env")

    print("\nIntegration check complete! Open http://127.0.0.1:8081/demo to test in your browser.")


if __name__ == "__main__":
    main()
