from __future__ import annotations

import base64
import io
import json
import logging
import struct
import wave
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from config import Settings
from lead_pipeline import public_lead
from main import create_app
from sarvam_client import SarvamClient, SarvamError
from skill_store import SkillStore
from teaching_flow import TeachingFlowStore
from test_lead_pipeline import Provider, TASK, fixture_plan
from test_service import FakeSarvamClient, make_test_client
from test_task_intake import TaskBackend, task_payload
from test_teaching_flow import PATH
from voice_pipeline import (
    AudioValidationError,
    build_segment_manifest,
    detect_standalone_option,
    validate_audio_bytes,
)


def make_wav(duration_seconds: float = 0.5, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * frames)
    return buf.getvalue()


SAMPLE_MP3 = b"\xff\xfb\x90\x64" + b"\x00" * 128


class VoiceProvider(Provider):
    def __init__(self) -> None:
        super().__init__()
        self.tts_calls: list[dict] = []
        self.stt_calls: list[dict] = []
        self.tts_fail = False
        self.stt_fail = False
        self.stt_text = "Validate before writing and report errors"
        self.stt_language = "en-IN"

    async def synthesize_speech(self, *, text, language_code=None, speaker=None, codec=None, sample_rate=None):
        self.tts_calls.append({"text": text, "language_code": language_code})
        if self.tts_fail:
            raise SarvamError("Bulbul unavailable", code="tts_upstream_error", status_code=503)
        return {
            "audio_bytes": SAMPLE_MP3,
            "content_type": "audio/mpeg",
            "codec": "mp3",
            "model": "bulbul:v4-flash",
            "speaker": "simran_en_customer",
            "language_code": language_code or "en-IN",
            "request_id": f"tts-{len(self.tts_calls)}",
            "latency_ms": 21.5,
        }

    async def transcribe_audio(self, *, audio_bytes, filename="recording.wav", content_type="audio/wav", mode="transcribe", language=None, keyterms=None):
        self.stt_calls.append({"size": len(audio_bytes), "content_type": content_type, "mode": mode, "language": language, "keyterms": keyterms})
        if self.stt_fail:
            raise SarvamError("Saaras unavailable", code="stt_upstream_error", status_code=503)
        return {
            "text": self.stt_text,
            "language_code": self.stt_language,
            "mode": mode,
            "model": "saaras:v4",
            "request_id": f"stt-{len(self.stt_calls)}",
            "latency_ms": 34.0,
        }


def open_lead_lesson(client: TestClient, backend: TaskBackend, tmp_path: Path):
    payload = task_payload()
    payload.update(title="CSV importer", description=TASK)
    root = client.post("/api/tasks", json=payload).json()
    classroom_id = root["intake"]["classroom_id"]
    assert classroom_id
    store = TeachingFlowStore(tmp_path / "teaching_flows.sqlite3")
    flow = store.get(f"learner-one:{PATH}")
    backend.question(public_lead(flow["lead"])["question"]["question"])
    return root, classroom_id, flow, store


def test_capabilities_reports_config_without_secrets(tmp_path: Path):
    provider = VoiceProvider()
    backend = TaskBackend()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        res = client.get("/api/sarvam/speech/capabilities")
        assert res.status_code == 200
        body = res.json()
        assert body["tts_available"] is True
        assert body["stt_available"] is True
        assert body["tts_model"] == "bulbul:v4-flash"
        assert body["stt_model"] == "saaras:v4"
        assert body["supports_streaming"] is False
        assert "en-IN" in body["tts_languages"]
        assert "test-key" not in json.dumps(body)

    with make_test_client(tmp_path / "nokey", api_key="", rust_handler=backend, structured_lead=True) as client:
        res = client.get("/api/sarvam/speech/capabilities")
        assert res.status_code == 200
        assert res.json()["tts_available"] is False
        assert res.json()["stt_available"] is False


def test_unauthenticated_speech_requests_rejected(tmp_path: Path):
    backend = TaskBackend()
    backend.authorized = False
    provider = VoiceProvider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        assert client.get("/api/sarvam/speech/capabilities").status_code == 401
        assert client.post("/api/sarvam/classrooms/missing/speech", json={"question_id": "q1", "revision": 1, "kind": "question"}).status_code == 401
        assert client.post(
            "/api/sarvam/classrooms/missing/transcripts",
            files={"file": ("a.wav", make_wav(), "audio/wav")},
            data={"question_id": "q1", "revision": 1, "capture_id": "c1"},
        ).status_code == 401


def test_full_voice_journey_no_early_dispatch_and_no_credit_from_speech(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    backend = TaskBackend()
    provider = VoiceProvider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        root, classroom_id, flow, store = open_lead_lesson(client, backend, tmp_path)
        lead = flow["lead"]
        initial_rev = lead["revision"]
        initial_qid = lead["question_id"]

        seg0 = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/speech",
            json={"question_id": initial_qid, "revision": initial_rev, "kind": "question", "readout_mode": "concise", "segment_index": 0},
        )
        assert seg0.status_code == 200
        s0 = seg0.json()
        assert s0["ai_generated"] is True
        assert s0["segment_index"] == 0
        assert s0["segment_count"] >= 1
        assert base64.b64decode(s0["audio_base64"]) == SAMPLE_MP3
        combined_tts = " ".join(c["text"] for c in provider.tts_calls)
        assert "acceptable" not in combined_tts.lower()
        assert "rubric" not in combined_tts.lower()

        secret_phrase = "Validate records carefully before writing 98765"
        provider.stt_text = secret_phrase
        tr = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/transcripts",
            files={"file": ("answer.wav", make_wav(0.8), "audio/wav")},
            data={"question_id": initial_qid, "revision": initial_rev, "capture_id": "cap-1", "mode": "transcribe"},
        )
        assert tr.status_code == 200
        tdata = tr.json()
        assert tdata["ok"] is True
        assert tdata["text"] == secret_phrase
        assert tdata["stale"] is False
        assert "confidence" not in tdata
        assert tdata["transcript_id"]

        assert store.get(f"learner-one:{PATH}")["lead"]["revision"] == initial_rev
        assert store.contributions("learner-one") == []
        assert backend.assignments == []
        assert secret_phrase not in caplog.text

        fetched = client.get(f"/api/sarvam/classrooms/{classroom_id}/transcripts/{tdata['transcript_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["text"] == secret_phrase

        event_id = str(uuid4())
        sub = client.post(
            PATH,
            json={
                "body": secret_phrase,
                "teaching": {
                    "event_id": event_id,
                    "question_id": initial_qid,
                    "revision": initial_rev,
                    "action": "answer",
                    "input_method": "voice",
                    "transcript_id": tdata["transcript_id"],
                    "transcript_edited": False,
                },
            },
        )
        assert sub.status_code == 201
        after = client.get(f"/api/sarvam/classrooms/{classroom_id}").json()
        assert after["revision"] == initial_rev + 1
        assert after["last_outcome"] == "correct"
        assert after["feedback"]
        assert backend.assignments == []

        fb = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/speech",
            json={"question_id": after["question_id"], "revision": after["revision"], "kind": "feedback", "segment_index": 0},
        )
        assert fb.status_code == 200
        assert fb.json()["segment_text"] in after["feedback"] or after["feedback"].startswith(fb.json()["segment_text"])

        dup = client.post(
            PATH,
            json={
                "body": secret_phrase,
                "teaching": {
                    "event_id": event_id,
                    "question_id": initial_qid,
                    "revision": initial_rev,
                    "action": "answer",
                    "input_method": "voice",
                    "transcript_id": tdata["transcript_id"],
                    "transcript_edited": False,
                },
            },
        )
        assert dup.status_code == 201
        assert dup.json() == sub.json()
        assert len(store.contributions("learner-one")) == 1

        for _ in range(2):
            cur = store.get(f"learner-one:{PATH}")
            backend.question(public_lead(cur["lead"])["question"]["question"])
            res = client.post(
                PATH,
                json={"body": "A", "teaching": {"event_id": str(uuid4()), "question_id": cur["lead"]["question_id"], "revision": cur["lead"]["revision"], "action": "answer", "option_id": "A", "input_method": "option"}},
            )
            assert res.status_code == 201

        assert backend.assignments == [root["id"]]


def test_cross_user_access_rejected_for_speech_and_transcripts(tmp_path: Path):
    backend = TaskBackend()
    provider = VoiceProvider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        _root, classroom_id, flow, _store = open_lead_lesson(client, backend, tmp_path)
        lead = flow["lead"]
        tr = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/transcripts",
            files={"file": ("answer.wav", make_wav(0.5), "audio/wav")},
            data={"question_id": lead["question_id"], "revision": lead["revision"], "capture_id": "cap-owner"},
        ).json()
        assert tr["ok"] is True

        backend.owner = "other-user"
        assert client.post(
            f"/api/sarvam/classrooms/{classroom_id}/speech",
            json={"question_id": lead["question_id"], "revision": lead["revision"], "kind": "question"},
        ).status_code == 404
        assert client.post(
            f"/api/sarvam/classrooms/{classroom_id}/transcripts",
            files={"file": ("answer.wav", make_wav(0.5), "audio/wav")},
            data={"question_id": lead["question_id"], "revision": lead["revision"], "capture_id": "cap-other"},
        ).status_code == 404
        assert client.get(f"/api/sarvam/classrooms/{classroom_id}/transcripts/{tr['transcript_id']}").status_code == 404


def test_stale_speech_stale_transcription_and_option_vs_reasoning(tmp_path: Path):
    backend = TaskBackend()
    provider = VoiceProvider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        _root, classroom_id, flow, store = open_lead_lesson(client, backend, tmp_path)
        lead = flow["lead"]
        old_qid = lead["question_id"]
        old_rev = lead["revision"]

        provider.stt_text = "option B"
        opt_only = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/transcripts",
            files={"file": ("a.wav", make_wav(0.5), "audio/wav")},
            data={"question_id": old_qid, "revision": old_rev, "capture_id": "cap-opt"},
        ).json()
        assert opt_only["suggested_option_id"] == "B"

        provider.stt_text = "Option B, because I think ignoring errors is faster"
        opt_reason = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/transcripts",
            files={"file": ("a.wav", make_wav(0.5), "audio/wav")},
            data={"question_id": old_qid, "revision": old_rev, "capture_id": "cap-reason"},
        ).json()
        assert opt_reason["suggested_option_id"] is None

        provider.kind = "incorrect_answer"
        wrong = client.post(
            PATH,
            json={"body": opt_reason["text"], "teaching": {"event_id": str(uuid4()), "question_id": old_qid, "revision": old_rev, "action": "answer", "input_method": "voice", "transcript_id": opt_reason["transcript_id"]}},
        )
        assert wrong.status_code == 201
        cur = store.get(f"learner-one:{PATH}")["lead"]
        assert cur["last_outcome"] == "incorrect"
        assert cur["revision"] == old_rev + 1

        stale_speech = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/speech",
            json={"question_id": old_qid, "revision": old_rev, "kind": "question"},
        )
        assert stale_speech.status_code == 409

        mismatch_ver = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/speech",
            json={"question_id": cur["question_id"], "revision": cur["revision"], "kind": "question", "content_version": "deadbeef"},
        )
        assert mismatch_ver.status_code == 409
        assert mismatch_ver.json()["code"] == "content_version_mismatch"

        provider.stt_text = "Late transcript from earlier question"
        stale_tr = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/transcripts",
            files={"file": ("a.wav", make_wav(0.5), "audio/wav")},
            data={"question_id": old_qid, "revision": old_rev, "capture_id": "cap-late"},
        ).json()
        assert stale_tr["stale"] is True
        assert stale_tr["question_id"] == old_qid
        assert stale_tr["suggested_option_id"] is None


def test_audio_validation_empty_silence_and_provider_failures(tmp_path: Path):
    backend = TaskBackend()
    provider = VoiceProvider()
    with make_test_client(tmp_path, rust_handler=backend, teaching_provider=provider, structured_lead=True) as client:
        _root, classroom_id, flow, store = open_lead_lesson(client, backend, tmp_path)
        lead = flow["lead"]
        url = f"/api/sarvam/classrooms/{classroom_id}/transcripts"
        form = {"question_id": lead["question_id"], "revision": lead["revision"], "capture_id": "cap-err"}

        assert client.post(url, files={"file": ("empty.wav", b"", "audio/wav")}, data=form).status_code == 400
        assert client.post(url, files={"file": ("txt.txt", b"not audio", "text/plain")}, data=form).status_code == 415
        assert client.post(url, files={"file": ("bad.wav", b"not-a-wav-file", "audio/wav")}, data=form).status_code == 400
        assert client.post(url, files={"file": ("long.wav", make_wav(32.0), "audio/wav")}, data=form).status_code == 400

        provider.stt_text = "   "
        empty = client.post(url, files={"file": ("quiet.wav", make_wav(0.5), "audio/wav")}, data=form)
        assert empty.status_code == 200
        assert empty.json()["ok"] is False
        assert empty.json()["code"] == "no_speech"
        assert store.get(f"learner-one:{PATH}")["lead"]["revision"] == lead["revision"]

        provider.stt_fail = True
        stt_down = client.post(url, files={"file": ("ok.wav", make_wav(0.5), "audio/wav")}, data=form)
        assert stt_down.status_code == 503

        provider.tts_fail = True
        tts_down = client.post(
            f"/api/sarvam/classrooms/{classroom_id}/speech",
            json={"question_id": lead["question_id"], "revision": lead["revision"], "kind": "question"},
        )
        assert tts_down.status_code == 503


def test_real_sarvam_client_bulbul_fallback_and_saaras_keyterms(monkeypatch: pytest.MonkeyPatch):
    seen_payloads: list[dict] = []

    async def fake_post(self, path, *, timeout, retries=0, **kwargs):
        if path == "/text-to-speech":
            seen_payloads.append(kwargs["json"])
            if "language_code" in kwargs["json"]:
                return httpx.Response(400, json={"error": "unsupported field language_code"})
            return httpx.Response(200, json={"request_id": "req-tts", "audios": [base64.b64encode(SAMPLE_MP3).decode("ascii")]})
        if path == "/speech-to-text":
            seen_payloads.append(kwargs["data"])
            return httpx.Response(200, json={"request_id": "req-stt", "transcript": "Hello world", "language_code": "en-IN"})
        raise AssertionError(path)

    monkeypatch.setattr(SarvamClient, "_post", fake_post)
    settings = Settings(
        sarvam_api_key="real-shape-key",
        sarvam_base_url="https://api.sarvam.ai",
        loka_rust_api_url="http://127.0.0.1:8082",
        port=8081,
        enable_auto_teach_intercept=True,
        prism_timeout_seconds=5.0,
        saaras_timeout_seconds=12.0,
        prism_min_probability=0.55,
        skill_store_path=Path("/tmp/unused-skills.json"),
    )
    client = SarvamClient(settings)
    import asyncio
    tts = asyncio.run(client.synthesize_speech(text="Test question", language_code="hi-IN"))
    assert tts["audio_bytes"] == SAMPLE_MP3
    assert "target_language_code" in seen_payloads[1]
    assert seen_payloads[1]["model"] == "bulbul:v4-flash"

    stt = asyncio.run(client.transcribe_audio(audio_bytes=make_wav(0.3), keyterms=["rate_limit", "Redis"]))
    assert stt["text"] == "Hello world"
    assert json.loads(seen_payloads[2]["keyterms"]) == ["rate_limit", "Redis"]


def test_detect_standalone_option_generalized():
    options = [
        {"id": "X1", "text": "Use pessimistic row locking"},
        {"id": "X2", "text": "Use optimistic version checks"},
        {"id": "X3", "text": "Drop concurrent writes silently"},
    ]
    assert detect_standalone_option("X2", options) == options[1]
    assert detect_standalone_option("option X1.", options) == options[0]
    assert detect_standalone_option("the second option", options) == options[1]
    assert detect_standalone_option("last option", options) == options[2]
    assert detect_standalone_option("Use optimistic version checks", options) == options[1]
    assert detect_standalone_option("Option X2 because it avoids lock contention", options) is None
    assert detect_standalone_option("X1, since transactions conflict often", options) is None
    assert detect_standalone_option("I pick X1 and X2", options) is None


def test_manifest_handles_dense_options_and_full_mode():
    public_state = {
        "question_id": "q-1",
        "revision": 1,
        "feedback": "",
        "question": {
            "explanation": "Choose the safest storage approach.",
            "example": "Consider two concurrent writers updating row 42.",
            "context": "A ledger service handles concurrent updates.",
            "question": "Which concurrency policy preserves invariants?",
            "options": [
                {"id": "1", "text": "A" * 160},
                {"id": "2", "text": "B" * 160},
            ],
        },
    }
    concise = build_segment_manifest(public_state, kind="question", readout_mode="concise", max_chars=240)
    assert concise.has_dense_content is True
    assert "Read all options" in concise.full_speech_text

    options_only = build_segment_manifest(public_state, kind="question", readout_mode="options_only", max_chars=240)
    assert "Option 1:" in options_only.full_speech_text
    assert "Option 2:" in options_only.full_speech_text
    assert all(len(seg.text) <= 240 for seg in options_only.segments)


def test_validate_audio_rejects_oversized_payload():
    with pytest.raises(AudioValidationError) as exc:
        validate_audio_bytes(b"RIFF0000WAVE" + b"\x00" * 500, "audio/wav", max_bytes=100, max_duration_seconds=30.0)
    assert exc.value.status_code == 413
