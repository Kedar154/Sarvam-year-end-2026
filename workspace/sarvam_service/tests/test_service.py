from __future__ import annotations

import base64
import gzip
import json
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from config import Settings
from main import create_app
from sarvam_client import SarvamClient, SarvamError
from skill_store import INITIAL_LOW_CONFIDENCE, SkillStore


class FakeSarvamClient(SarvamClient):
    """Deterministic test double so pytest runs offline in milliseconds."""

    def __init__(self, settings: Settings, *, fail_prism: bool = False) -> None:
        super().__init__(settings)
        self.fail_prism = fail_prism

    async def decide_teaching_mode(self, state: dict) -> dict:
        if self.fail_prism:
            raise SarvamError("Simulated Sarvam outage")

        skill = state["skill_level"]
        deadline = state["deadline_hours"]
        risk = state["risk_score"]
        if deadline <= 6 or skill >= 70 or risk >= 0.75:
            choice = "direct_helping"
            probs = {"direct_helping": 0.91, "partial_assist": 0.07, "teaching_mode": 0.02}
        elif deadline >= 24 and skill < 45:
            choice = "teaching_mode"
            probs = {"direct_helping": 0.04, "partial_assist": 0.10, "teaching_mode": 0.86}
        else:
            choice = "partial_assist"
            probs = {"direct_helping": 0.12, "partial_assist": 0.79, "teaching_mode": 0.09}
        return {
            "choice": choice,
            "probabilities": probs,
            "choice_probability": probs[choice],
            "latency_ms": 42.0,
        }

    async def score_skill_evidence(
        self,
        *,
        topic: str,
        task_description: str,
        evidence_text: str,
        evidence_kind: str = "user_explanation",
    ) -> dict:
        if "novice" in evidence_text.lower():
            return {"assessed_skill": 28.0, "probabilities": {"beginner": 0.8}, "latency_ms": 38.0}
        if "expert" in evidence_text.lower():
            return {"assessed_skill": 88.0, "probabilities": {"expert": 0.9}, "latency_ms": 38.0}
        return {"assessed_skill": 54.0, "probabilities": {"intermediate": 0.85}, "latency_ms": 38.0}

    async def transcribe_audio(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "recording.wav",
        content_type: str = "audio/wav",
        mode: str = "transcribe",
        language: str | None = None,
    ) -> dict:
        return {
            "text": "Use Redis token bucket with local fallback",
            "language_code": "en-IN",
            "mode": mode,
            "latency_ms": 180.0,
        }


def make_test_client(
    tmp_path: Path,
    *,
    fail_prism: bool = False,
    api_key: str = "test-key",
    rust_captured: list[dict] | None = None,
    rust_handler=None,
    real_sarvam: bool = False,
    structured_lead: bool = False,
    teaching_provider=None,
    github_transport=None,
) -> TestClient:
    captured = rust_captured if rust_captured is not None else []

    def fake_rust_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/world/me":
            return httpx.Response(200, json={"id": "default_dev"})
        body_text = request.content.decode("utf-8") if request.content else ""
        captured.append({"method": request.method, "path": request.url.path, "body": body_text})
        if request.method == "GET" and request.url.path.endswith("/messages"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/messages"):
            return httpx.Response(201, json={"id": "msg-123", "echo": json.loads(body_text)})
        return httpx.Response(200, json={"from_rust": True, "path": request.url.path})

    settings = Settings(
        sarvam_api_key=api_key,
        sarvam_base_url="https://api.sarvam.ai",
        loka_rust_api_url="http://127.0.0.1:8082",
        port=8081,
        enable_auto_teach_intercept=True,
        prism_timeout_seconds=5.0,
        saaras_timeout_seconds=12.0,
        prism_min_probability=0.55,
        skill_store_path=tmp_path / "skills.json",
        enable_structured_lead=structured_lead,
    )
    app = create_app(
        settings=settings,
        sarvam_client=teaching_provider or (SarvamClient(settings) if real_sarvam else FakeSarvamClient(settings, fail_prism=fail_prism)),
        skill_store=SkillStore(settings.skill_store_path),
        rust_transport=httpx.MockTransport(rust_handler or fake_rust_handler),
        github_transport=github_transport,
    )
    return TestClient(app)


def test_same_task_switches_between_teaching_and_direct_helping(tmp_path: Path) -> None:
    client = make_test_client(tmp_path)

    r1 = client.post(
        "/api/sarvam/teach/decide",
        json={
            "user_id": "u1",
            "task_description": "Implement rate limiter middleware",
            "topic": "rate_limiting",
            "skill_level": 25,
            "familiarity": "low",
            "risk_score": 0.25,
            "task_type": "personal",
            "deadline_hours": 72,
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["mode"] == "teaching_mode"
    assert d1["assessment_source"] == "sarvam_prism"

    r2 = client.post(
        "/api/sarvam/teach/decide",
        json={
            "user_id": "u1",
            "task_description": "Implement rate limiter middleware",
            "topic": "rate_limiting",
            "skill_level": 25,
            "familiarity": "low",
            "risk_score": 0.90,
            "task_type": "production",
            "deadline_hours": 1.5,
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["mode"] == "direct_helping"
    assert d2["assessment_source"] == "hard_guardrail"


def test_partial_assist_and_prism_outage_fallback(tmp_path: Path) -> None:
    client = make_test_client(tmp_path, fail_prism=True)
    r = client.post(
        "/api/sarvam/teach/decide",
        json={
            "user_id": "u2",
            "task_description": "Add optimistic locking",
            "topic": "sql_concurrency",
            "skill_level": 52,
            "familiarity": "medium",
            "risk_score": 0.45,
            "task_type": "staging",
            "deadline_hours": 16,
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["mode"] == "partial_assist"
    assert data["assessment_source"] == "deterministic_fallback"


def test_skill_seed_starts_low_confidence_and_agreement_increases_it(tmp_path: Path) -> None:
    client = make_test_client(tmp_path)

    seed_resp = client.post(
        "/api/sarvam/skills/seed",
        json={
            "user_id": "emp_1",
            "company_work_summary": "Maintains React dashboard, never touched Redis.",
            "personal_work_summary": "Built one toy FastAPI app.",
            "topics": [{"topic": "redis_caching", "initial_skill": 30.0, "times_worked_on": 1}],
        },
    )
    assert seed_resp.status_code == 200
    topic = seed_resp.json()["topics"]["redis_caching"]
    assert topic["skill_score"] == 30.0
    assert topic["confidence_score"] == INITIAL_LOW_CONFIDENCE

    re1 = client.post(
        "/api/sarvam/skills/reassess",
        json={
            "user_id": "emp_1",
            "topic": "redis_caching",
            "user_input": "novice explanation: maybe put keys in memory",
        },
    )
    assert re1.status_code == 200
    d1 = re1.json()
    assert d1["confidence_direction"] == "increased"
    assert d1["new_confidence"] > d1["previous_confidence"]

    re2 = client.post(
        "/api/sarvam/skills/reassess",
        json={
            "user_id": "emp_1",
            "topic": "redis_caching",
            "user_input": "expert explanation of Redis Cluster hash slots and Lua atomicity",
        },
    )
    assert re2.status_code == 200
    d2 = re2.json()
    assert d2["confidence_direction"] == "decreased"
    assert d2["new_confidence"] < d2["previous_confidence"]
    assert d2["new_skill"] > d2["previous_skill"]


def test_saaras_intercepts_loka_rust_dictation_routes_directly(tmp_path: Path) -> None:
    client = make_test_client(tmp_path)

    r_mp = client.post(
        "/api/sarvam/speech/transcribe",
        files={"file": ("sample.wav", b"RIFF0000WAVEfmt ", "audio/wav")},
        data={"mode": "codemix", "language": "en"},
    )
    assert r_mp.status_code == 200
    assert r_mp.json()["text"] == "Use Redis token bucket with local fallback"

    # Exact Loka Rust paths intercepted by Python layer
    r_status = client.get("/api/world/dictation")
    assert r_status.status_code == 200
    assert r_status.json()["wispr"] is True

    encoded = base64.b64encode(b"RIFF0000WAVEfmt ").decode("ascii")
    r_loka = client.post(
        "/api/world/dictation/transcribe",
        json={"audio": encoded, "language": "en", "before": "", "after": ""},
    )
    assert r_loka.status_code == 200
    assert r_loka.json() == {"text": "Use Redis token bucket with local fallback"}


def test_python_layer_intercepts_rust_agent_messages_and_proxies_everything_else(tmp_path: Path) -> None:
    captured: list[dict] = []
    client = make_test_client(tmp_path, rust_captured=captured)

    # 1. Normal agent prompt gets enriched by Prism and forwarded to Rust!
    r_msg = client.post(
        "/api/world/agents/agent-uuid-1/messages",
        headers={"x-loka-topic": "oauth_jwt", "x-loka-deadline-hours": "72", "x-loka-risk-score": "0.35", "x-loka-skill-level": "20"},
        json={"body": "Add JWT refresh token rotation"},
    )
    assert r_msg.status_code == 201
    assert r_msg.headers["x-sarvam-teaching-mode"] == "teaching_mode"
    forwarded = r_msg.json()["echo"]["body"]
    assert "[LOKA TEACHING LAYER: TEACHING_MODE | topic=oauth_jwt]" in forwarded
    assert "Add JWT refresh token rotation" in forwarded

    # 2. Operational permission answer (`answers` set) passes through untouched to Rust!
    r_ans = client.post(
        "/api/world/agents/agent-uuid-1/messages",
        json={"body": "Approve plan", "answers": "question-uuid-9"},
    )
    assert r_ans.status_code == 201
    assert r_ans.json()["echo"]["body"] == "Approve plan"

    # 3. Any other Rust route (e.g. /api/world/quests) passes straight through to Rust!
    r_other = client.get("/api/world/quests")
    assert r_other.status_code == 200
    assert r_other.json() == {"from_rust": True, "path": "/api/world/quests"}


def test_prism_numeric_index_score_probabilities() -> None:
    from sarvam_client import SKILL_LEVEL_WEIGHTS

    # Matches real Sarvam Prism `score` API probability keys ("0".."4")
    probs = {"0": 0.01, "1": 0.03, "2": 0.425, "3": 0.402, "4": 0.133}
    expected = sum(SKILL_LEVEL_WEIGHTS[k] * v for k, v in probs.items()) / sum(probs.values())
    assert 65.0 < expected < 70.0


def test_demo_serves_valid_javascript(tmp_path: Path) -> None:
    node = shutil.which("node") or shutil.which("node.exe")
    if node is None:
        pytest.skip("Node.js is required to check the demo's JavaScript syntax")
    with make_test_client(tmp_path) as client:
        response = client.get("/demo")
    assert response.status_code == 200
    scripts = re.findall(r"<script>(.*?)</script>", response.text, re.DOTALL)
    assert scripts
    for script in scripts:
        result = subprocess.run(
            [node, "--check"], input=script, text=True, capture_output=True
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("skill_header", ["abc", "-1", "101", "nan"])
def test_invalid_teaching_header_preserves_agent_message(tmp_path: Path, skill_header: str) -> None:
    with make_test_client(tmp_path) as client:
        response = client.post(
            "/api/world/agents/test/messages",
            headers={"x-loka-skill-level": skill_header},
            json={"body": "Add a cache"},
        )
    assert response.status_code == 201
    assert response.json()["echo"] == {"body": "Add a cache"}
    assert "x-sarvam-teaching-mode" not in response.headers


def test_compressed_backend_response_is_decodable(tmp_path: Path) -> None:
    def compressed_response(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=gzip.compress(b'{"ok":true}'),
            headers={"content-type": "application/json", "content-encoding": "gzip"},
        )

    with make_test_client(tmp_path, rust_handler=compressed_response) as client:
        response = client.get("/api/world/quests")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "content-encoding" not in response.headers


def test_browser_compression_preferences_are_not_sent_upstream(tmp_path: Path) -> None:
    def backend(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, json={"ok": True})

    with make_test_client(tmp_path, rust_handler=backend) as client:
        response = client.get(
            "/api/world/me", headers={"accept-encoding": "gzip, deflate, br, zstd"}
        )
    assert response.status_code == 200
    assert response.json() == {"ok": True}


@pytest.mark.parametrize("body", ["Skip", "Skip for now", "Skip setup", "Continue"])
def test_setup_control_replies_are_not_wrapped(tmp_path: Path, body: str) -> None:
    with make_test_client(tmp_path) as client:
        response = client.post(
            "/api/world/agents/test/messages", json={"body": body}
        )
    assert response.status_code == 201
    assert response.json()["echo"] == {"body": body}
    assert "x-sarvam-teaching-mode" not in response.headers


@pytest.mark.parametrize("error_type", [httpx.ReadTimeout, httpx.ConnectError])
def test_sarvam_transport_failures_use_existing_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_type: type[httpx.RequestError]
) -> None:
    async def fail_request(*args, **kwargs):
        raise error_type("simulated upstream failure")

    monkeypatch.setattr(httpx.AsyncClient, "post", fail_request)
    with make_test_client(tmp_path, real_sarvam=True) as client:
        reassess = client.post(
            "/api/sarvam/skills/reassess",
            json={"topic": "caching", "user_input": "cache popular keys"},
        )
        assert reassess.status_code == 200
        assert reassess.json()["assessment_source"] == "heuristic_fallback"
        speech = client.post(
            "/api/sarvam/speech/transcribe",
            files={"file": ("sample.wav", b"RIFF0000WAVEfmt ", "audio/wav")},
        )
        assert speech.status_code == 502
        assert error_type.__name__ in speech.json()["detail"]

