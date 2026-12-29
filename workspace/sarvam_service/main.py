from __future__ import annotations

import base64
import asyncio
from collections import deque
import json
import logging
import re
import copy
import hashlib
import time
from uuid import UUID, uuid4
from typing import Any, Literal

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from config import Settings, get_settings
from sarvam_client import SarvamClient, SarvamError
from schemas import (
    LokaDictateRequest,
    SaarasMode,
    SkillReassessRequest,
    SkillReassessResponse,
    SkillSeedRequest,
    SpeechTranscribeResponse,
    TaskType,
    TeachDecideRequest,
    TeachDecideResponse,
    UserSkillProfile,
)
from task_intake import extract_chat_intake, intake_request, is_task_request, missing_intake_fields
from skill_store import SkillStore
from teaching_engine import TeachingEngine, heuristic_skill_score_from_text, summarize_mode_reason
from teaching_flow import TeachingFlowStore, classroom_discussion, classroom_task, intake_details_turn, needs_scaffolding, scaffold_turn, teaching_turn
from lead_pipeline import (
    Submission,
    initialize_lead,
    lead_prompt,
    public_lead,
    respond as respond_to_lead,
    synthesize_concept_assessment,
)
from github_onboarding import GitHubScanError, scan_profile
from knowledge_graph import SYNTHESIS_VALIDATOR_VERSION
from task_brief import implementation_brief
from voice_pipeline import (
    AudioValidationError,
    ReadoutMode,
    SpeechKind,
    build_segment_manifest,
    detect_standalone_option,
    extract_question_keyterms,
    validate_audio_bytes,
)

logger = logging.getLogger(__name__)

class SpeechSynthesisRequest(BaseModel):
    question_id: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)
    kind: SpeechKind
    language_code: str | None = Field(default=None, max_length=20)
    readout_mode: ReadoutMode = "concise"
    segment_index: int = Field(default=0, ge=0, le=50)
    content_version: str | None = Field(default=None, max_length=64)


class GitHubScanRequest(BaseModel):
    profile: str = Field(min_length=1, max_length=200)


class GitHubAcceptRequest(BaseModel):
    scan_id: str = Field(min_length=1, max_length=64)
    concept_ids: list[str] = Field(min_length=1, max_length=100)


class _UserRateLimiter:
    def __init__(self, max_per_minute: int) -> None:
        self.max_per_minute = max(1, max_per_minute)
        self._hits: dict[str, deque[float]] = {}

    def allow(self, user_id: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        bucket = self._hits.setdefault(user_id, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_per_minute:
            return False
        bucket.append(now)
        return True

MAX_AUDIO_BYTES = 16 * 1024 * 1024
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


class ActiveInterceptContext(BaseModel):
    """Default 4-factor context used when intercepting Kalo Rust messages automatically."""

    user_id: str = "default_dev"
    topic: str = "general_engineering"
    risk_score: float = Field(default=0.35, ge=0.0, le=1.0)
    task_type: TaskType = "personal"
    deadline_hours: float = Field(default=48.0, ge=0.0)
    enabled: bool = True


DEMO_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Kalo x Sarvam Python Layer (On Top of Rust)</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 920px; margin: 24px auto; padding: 0 16px; background: #0f172a; color: #e2e8f0; }
    h1, h2 { color: #f8fafc; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 16px; margin-bottom: 16px; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
    label { display: block; font-size: 13px; color: #94a3b8; margin-bottom: 4px; }
    input, select, textarea { width: 100%; box-sizing: border-box; padding: 8px; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; }
    button { background: #3b82f6; color: white; border: none; padding: 10px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-right: 8px; margin-top: 8px; }
    button.secondary { background: #475569; }
    pre { background: #020617; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 13px; white-space: pre-wrap; }
    .pill { display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }
    .direct_helping { background: #dc2626; }
    .partial_assist { background: #d97706; }
    .teaching_mode { background: #16a34a; }
  </style>
</head>
<body>
  <h1>Kalo x Sarvam Python Layer (Sits Directly On Top of Rust)</h1>
  <p>Intercepts Kalo Rust messages for <b>Sarvam Prism</b> teaching decisions and Kalo dictation for <b>Sarvam Saaras v4</b> STT.</p>

  <div class="card">
    <h2>1. Decide Teaching Mode (Sarvam Prism) & Set Live Rust Proxy Context</h2>
    <div class="grid">
      <div><label>User ID</label><input id="userId" value="dev_1" /></div>
      <div><label>Topic / Concept</label><input id="topic" value="distributed_rate_limiting" /></div>
      <div><label>Skill Level (0-100)</label><input id="skill" type="number" value="25" min="0" max="100" /></div>
      <div><label>Familiarity</label>
        <select id="familiarity"><option value="low" selected>low</option><option value="medium">medium</option><option value="high">high</option></select>
      </div>
      <div><label>Risk Score (0.0-1.0)</label><input id="risk" type="number" step="0.05" value="0.30" min="0" max="1" /></div>
      <div><label>Task Type</label>
        <select id="taskType"><option value="personal" selected>personal</option><option value="staging">staging</option><option value="production">production</option></select>
      </div>
      <div><label>Deadline (hours)</label><input id="deadline" type="number" step="0.5" value="72" min="0" /></div>
    </div>
    <div style="margin-top:10px;">
      <label>Task Description</label>
      <textarea id="taskDesc" rows="2">Implement token-bucket rate limiting middleware for the Rust API.</textarea>
    </div>
    <button onclick="runDecide()">Test Prism Decision</button>
    <button class="secondary" onclick="saveContext()">Apply to Live Rust Proxy</button>
    <button class="secondary" onclick="presetUrgent()">Preset: Urgent Prod</button>
    <button class="secondary" onclick="presetTeaching()">Preset: Far Deadline + Low Skill</button>
    <button class="secondary" onclick="presetPartial()">Preset: Moderate Skill</button>
    <div id="modeBadge" style="margin-top:10px;"></div>
    <pre id="decideOut">Click "Test Prism Decision" to run...</pre>
  </div>

  <div class="card">
    <h2>2. Voice Input (Saaras v4 STT) + Skill & Confidence Reassessment (Prism)</h2>
    <label>Upload Audio Clip (WAV/MP3/WEBM <= 25s) to Transcribe with Saaras v4</label>
    <input id="audioFile" type="file" accept="audio/*" />
    <select id="sttMode" style="width:auto; margin-top:8px;">
      <option value="transcribe">transcribe</option>
      <option value="codemix">codemix (Hinglish)</option>
      <option value="translate">translate</option>
    </select>
    <button onclick="runSTT()">Transcribe with Saaras v4</button>
    <div style="margin-top:10px;">
      <label>Developer Explanation / System Design Answer (editable transcript)</label>
      <textarea id="userInput" rows="3">We will place a Redis-backed token bucket middleware before route handlers, keyed by user_id, with atomic Lua refill and a local fail-open fallback if Redis times out.</textarea>
    </div>
    <button onclick="runReassess()">Reassess Skill & Update Confidence (Prism)</button>
    <pre id="reassessOut">Submit an explanation to watch skill score & confidence update...</pre>
  </div>

  <script>
    function presetUrgent() {
      document.getElementById('skill').value = 25;
      document.getElementById('familiarity').value = 'low';
      document.getElementById('risk').value = 0.90;
      document.getElementById('taskType').value = 'production';
      document.getElementById('deadline').value = 1.5;
    }
    function presetTeaching() {
      document.getElementById('skill').value = 25;
      document.getElementById('familiarity').value = 'low';
      document.getElementById('risk').value = 0.25;
      document.getElementById('taskType').value = 'personal';
      document.getElementById('deadline').value = 72;
    }
    function presetPartial() {
      document.getElementById('skill').value = 55;
      document.getElementById('familiarity').value = 'medium';
      document.getElementById('risk').value = 0.45;
      document.getElementById('taskType').value = 'staging';
      document.getElementById('deadline').value = 16;
    }
    async function runDecide() {
      const payload = {
        user_id: document.getElementById('userId').value,
        topic: document.getElementById('topic').value,
        task_description: document.getElementById('taskDesc').value,
        skill_level: parseFloat(document.getElementById('skill').value),
        familiarity: document.getElementById('familiarity').value,
        risk_score: parseFloat(document.getElementById('risk').value),
        task_type: document.getElementById('taskType').value,
        deadline_hours: parseFloat(document.getElementById('deadline').value),
      };
      const res = await fetch('/api/sarvam/teach/decide', { method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(payload) });
      const data = await res.json();
      document.getElementById('modeBadge').innerHTML = data.mode ? `<span class="pill ${data.mode}">${data.mode_label}</span> (${data.assessment_source})` : '';
      document.getElementById('decideOut').textContent = JSON.stringify(data, null, 2);
    }
    async function saveContext() {
      const payload = {
        user_id: document.getElementById('userId').value,
        topic: document.getElementById('topic').value,
        risk_score: parseFloat(document.getElementById('risk').value),
        task_type: document.getElementById('taskType').value,
        deadline_hours: parseFloat(document.getElementById('deadline').value),
        enabled: true,
      };
      const res = await fetch('/api/sarvam/context', { method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(payload) });
      const data = await res.json();
      document.getElementById('decideOut').textContent = 'Live Rust Proxy Context Updated:\n' + JSON.stringify(data, null, 2);
    }
    async function runSTT() {
      const fileInput = document.getElementById('audioFile');
      if (!fileInput.files.length) { alert('Choose an audio file first'); return; }
      const form = new FormData();
      form.append('file', fileInput.files[0]);
      form.append('mode', document.getElementById('sttMode').value);
      const res = await fetch('/api/sarvam/speech/transcribe', { method: 'POST', body: form });
      const data = await res.json();
      if (data.text) document.getElementById('userInput').value = data.text;
      document.getElementById('reassessOut').textContent = JSON.stringify(data, null, 2);
    }
    async function runReassess() {
      const payload = {
        user_id: document.getElementById('userId').value,
        topic: document.getElementById('topic').value,
        task_description: document.getElementById('taskDesc').value,
        user_input: document.getElementById('userInput').value,
      };
      const res = await fetch('/api/sarvam/skills/reassess', { method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(payload) });
      const data = await res.json();
      document.getElementById('reassessOut').textContent = JSON.stringify(data, null, 2);
    }
  </script>
</body>
</html>
"""


def _filter_headers(headers: Any) -> dict[str, str]:
    return {
        k: v
        for k, v in headers.items()
        if k.lower() not in HOP_BY_HOP_HEADERS
    }


def _should_skip_message_interception(payload: dict[str, Any]) -> bool:
    """Never alter operational question answers, shell commands, or empty bodies."""
    if payload.get("answers") is not None or payload.get("changes") is not None or payload.get("reply_to") is not None:
        return True
    text = str(payload.get("body") or "").strip()
    if not text:
        return True
    if text.casefold() in {"skip", "skip for now", "skip setup", "continue"}:
        return True
    if text.startswith("!") or text.startswith("/") or text.startswith("[LOKA TEACHING LAYER:"):
        return True
    return False


def create_app(
    settings: Settings | None = None,
    sarvam_client: SarvamClient | None = None,
    skill_store: SkillStore | None = None,
    rust_transport: httpx.AsyncBaseTransport | None = None,
    github_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    sarvam = sarvam_client or SarvamClient(cfg)
    store = skill_store or SkillStore(cfg.skill_store_path)
    engine = TeachingEngine(settings=cfg, sarvam=sarvam, store=store)
    active_ctx = ActiveInterceptContext(enabled=cfg.enable_auto_teach_intercept)
    flows = TeachingFlowStore(cfg.skill_store_path.with_name("teaching_flows.sqlite3"))
    flow_locks: dict[str, asyncio.Lock] = {}
    speech_semaphore = asyncio.Semaphore(cfg.speech_concurrency_limit)
    github_limiter = _UserRateLimiter(5)
    speech_limiter = _UserRateLimiter(cfg.speech_user_rate_limit_per_minute)

    app = FastAPI(
        title="Kalo x Sarvam Python Layer (On Top of Rust)",
        version="0.2.0",
        description=(
            "Transparent Python middleware layer sitting directly on top of Kalo's Rust backend. "
            "Intercepts agent messages for Sarvam Prism teaching mode + confidence scoring, "
            "intercepts dictation for Sarvam Saaras v4 STT, and forwards all other traffic to Rust."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:8081",
            "http://127.0.0.1:8081",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _rust_client(timeout: float = 30.0) -> httpx.AsyncClient:
        if rust_transport is not None:
            return httpx.AsyncClient(transport=rust_transport, timeout=timeout)
        return httpx.AsyncClient(timeout=timeout)

    async def _forward_to_rust(
        request: Request,
        path: str,
        *,
        override_body: bytes | None = None,
        extra_response_headers: dict[str, str] | None = None,
    ) -> Response:
        query = f"?{request.url.query}" if request.url.query else ""
        target_url = f"{cfg.loka_rust_api_url}/{path.lstrip('/')}{query}"
        headers = _filter_headers(request.headers)
        headers["accept-encoding"] = "identity"
        body = override_body if override_body is not None else await request.body()

        accept = request.headers.get("accept", "").lower()
        is_sse = "text/event-stream" in accept or path.endswith("/stream")

        if is_sse:
            client = _rust_client(timeout=None)
            try:
                req = client.build_request(request.method, target_url, headers=headers, content=body)
                upstream = await client.send(req, stream=True)
            except httpx.RequestError as exc:
                await client.aclose()
                raise HTTPException(
                    status_code=502,
                    detail=f"Kalo Rust backend unreachable at {cfg.loka_rust_api_url}: {exc}",
                ) from exc

            async def _stream_gen():
                try:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                finally:
                    await upstream.aclose()
                    await client.aclose()

            resp_headers = _filter_headers(upstream.headers)
            if extra_response_headers:
                resp_headers.update(extra_response_headers)
            return StreamingResponse(
                _stream_gen(),
                status_code=upstream.status_code,
                headers=resp_headers,
                media_type=upstream.headers.get("content-type"),
            )

        try:
            async with _rust_client(timeout=60.0) as client:
                upstream = await client.request(
                    request.method,
                    target_url,
                    headers=headers,
                    content=body,
                )
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Kalo Rust backend unreachable at {cfg.loka_rust_api_url}: {exc}",
            ) from exc

        resp_headers = _filter_headers(upstream.headers)
        # HTTPX has already decompressed upstream.content.
        resp_headers.pop("content-encoding", None)
        if extra_response_headers:
            resp_headers.update(extra_response_headers)
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers=resp_headers,
            media_type=upstream.headers.get("content-type"),
        )

    # =========================================================================
    # 1. SARVAM TEACHING SUBSYSTEM & SKILL/CONFIDENCE APIs
    # =========================================================================

    @app.get("/health")
    @app.get("/api/sarvam/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "mode": "python_layer_over_rust",
            "sarvam_api_key_configured": cfg.has_api_key,
            "loka_rust_api_url": cfg.loka_rust_api_url,
            "auto_teach_intercept_enabled": active_ctx.enabled,
            "models": {"decision": "sarvam-prism", "stt": cfg.stt_model, "tts": cfg.tts_model},
        }

    @app.get("/demo", response_class=HTMLResponse)
    @app.get("/api/sarvam/demo", response_class=HTMLResponse)
    async def demo_page() -> HTMLResponse:
        return HTMLResponse(DEMO_HTML)

    @app.get("/api/sarvam/context", response_model=ActiveInterceptContext)
    async def get_intercept_context() -> ActiveInterceptContext:
        return active_ctx

    @app.post("/api/sarvam/context", response_model=ActiveInterceptContext)
    async def set_intercept_context(ctx: ActiveInterceptContext) -> ActiveInterceptContext:
        active_ctx.user_id = ctx.user_id
        active_ctx.topic = ctx.topic
        active_ctx.risk_score = ctx.risk_score
        active_ctx.task_type = ctx.task_type
        active_ctx.deadline_hours = ctx.deadline_hours
        active_ctx.enabled = ctx.enabled
        return active_ctx

    @app.post("/teach/decide", response_model=TeachDecideResponse)
    @app.post("/api/sarvam/teach/decide", response_model=TeachDecideResponse)
    async def teach_decide(req: TeachDecideRequest) -> TeachDecideResponse:
        return await engine.decide(req)

    @app.post("/skills/seed", response_model=UserSkillProfile)
    @app.post("/api/sarvam/skills/seed", response_model=UserSkillProfile)
    async def seed_skills(req: SkillSeedRequest) -> UserSkillProfile:
        combined_work = (
            f"Company work:\n{req.company_work_summary}\n\nPersonal work:\n{req.personal_work_summary}"
        ).strip()

        for item in req.topics:
            if item.initial_skill is not None:
                initial_skill = item.initial_skill
            elif combined_work and cfg.has_api_key:
                try:
                    scored = await sarvam.score_skill_evidence(
                        topic=item.topic,
                        task_description="Initial review of company and personal engineering work",
                        evidence_text=combined_work,
                        evidence_kind="company_and_personal_work_history",
                    )
                    initial_skill = scored["assessed_skill"]
                except SarvamError:
                    initial_skill = heuristic_skill_score_from_text(combined_work)
            elif combined_work:
                initial_skill = heuristic_skill_score_from_text(combined_work)
            else:
                initial_skill = 30.0

            store.seed_topic(
                user_id=req.user_id,
                topic=item.topic,
                initial_skill=initial_skill,
                times_worked_on=item.times_worked_on,
                company_work_summary=req.company_work_summary,
                personal_work_summary=req.personal_work_summary,
            )
        return store.get_profile(req.user_id)

    @app.post("/skills/reassess", response_model=SkillReassessResponse)
    @app.post("/api/sarvam/skills/reassess", response_model=SkillReassessResponse)
    async def reassess_skill(req: SkillReassessRequest) -> SkillReassessResponse:
        probs: dict[str, float] | None = None
        if req.override_assessed_skill is not None:
            assessed_y = req.override_assessed_skill
            source = "manual_override"
        else:
            try:
                scored = await sarvam.score_skill_evidence(
                    topic=req.topic,
                    task_description=req.task_description or f"Work on {req.topic}",
                    evidence_text=req.user_input,
                    evidence_kind="developer_system_design_or_answer",
                )
                assessed_y = scored["assessed_skill"]
                probs = scored["probabilities"]
                source = "sarvam_prism"
            except SarvamError:
                assessed_y = heuristic_skill_score_from_text(req.user_input)
                source = "heuristic_fallback"

        _, record, direction = store.record_reassessment(
            user_id=req.user_id,
            topic=req.topic,
            assessed_skill_y=assessed_y,
            source=source,
            evidence_excerpt=req.user_input,
        )

        explanation = (
            f"Prior skill X={record.previous_skill}, new assessment Y={record.assessed_skill} "
            f"(|Y - X|={record.agreement_delta}). Confidence {direction} from "
            f"{record.previous_confidence} to {record.new_confidence}; updated skill={record.new_skill}."
        )
        return SkillReassessResponse(
            user_id=req.user_id,
            topic=req.topic.strip().lower(),
            previous_skill=record.previous_skill,
            assessed_skill_y=record.assessed_skill,
            new_skill=record.new_skill,
            agreement_delta=record.agreement_delta,
            previous_confidence=record.previous_confidence,
            new_confidence=record.new_confidence,
            confidence_direction=direction,  # type: ignore[arg-type]
            assessment_source=source,  # type: ignore[arg-type]
            prism_level_probabilities=probs,
            explanation=explanation,
        )

    @app.get("/skills/{user_id}", response_model=UserSkillProfile)
    @app.get("/api/sarvam/skills/{user_id}", response_model=UserSkillProfile)
    async def get_skills(user_id: str) -> UserSkillProfile:
        return store.get_profile(user_id)

    @app.get("/skills/graph/{user_id}")
    @app.get("/api/sarvam/skills/graph/{user_id}")
    async def get_user_skill_graph(user_id: str) -> JSONResponse:
        return JSONResponse(content=flows.knowledge_graph(user_id))

    @app.get("/skills/graph/{user_id}/{concept_id}")
    @app.get("/api/sarvam/skills/graph/{user_id}/{concept_id}")
    async def get_user_concept_detail(user_id: str, concept_id: str) -> JSONResponse:
        detail = flows.concept_detail(user_id, concept_id)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Unknown concept: {concept_id}")
        return JSONResponse(content=detail)

    @app.post("/speech/transcribe", response_model=SpeechTranscribeResponse)
    @app.post("/api/sarvam/speech/transcribe", response_model=SpeechTranscribeResponse)
    async def speech_transcribe(
        file: UploadFile = File(...),
        mode: SaarasMode = Form(default="transcribe"),
        language: str | None = Form(default=None),
    ) -> SpeechTranscribeResponse:
        audio_bytes = await file.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Uploaded audio file is empty")
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio clip exceeds 16 MB limit")

        try:
            result = await sarvam.transcribe_audio(
                audio_bytes=audio_bytes,
                filename=file.filename or "recording.wav",
                content_type=file.content_type or "audio/wav",
                mode=mode,
                language=language,
            )
        except SarvamError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        return SpeechTranscribeResponse(
            text=result["text"],
            language_code=result["language_code"],
            mode=result["mode"],
            latency_ms=result["latency_ms"],
        )

    # =========================================================================
    # 2. LOKA RUST INTERCEPTORS (Saaras v4 Dictation + Prism Agent Messages)
    # =========================================================================

    @app.get("/api/world/dictation")
    @app.get("/world/dictation")
    async def intercept_loka_dictation_status() -> dict[str, bool]:
        # Matches api/src/routes/voice.rs -> dictation()
        return {"wispr": cfg.has_api_key, "sarvam": cfg.has_api_key}

    @app.post("/api/world/dictation/transcribe")
    @app.post("/world/dictation/transcribe")
    async def intercept_loka_dictation_transcribe(body: LokaDictateRequest) -> JSONResponse:
        # Matches api/src/routes/voice.rs -> dictate(Json<DictateBody>)
        if not cfg.has_api_key:
            return JSONResponse(
                status_code=412,
                content={"error": "Set SARVAM_API_KEY in sarvam_service/.env to dictate with Sarvam Saaras"},
            )
        if not body.audio:
            return JSONResponse(status_code=400, content={"error": "The recording could not be read"})
        try:
            wav_bytes = base64.b64decode(body.audio, validate=True)
        except Exception:
            return JSONResponse(status_code=400, content={"error": "The recording could not be read"})

        if len(wav_bytes) > MAX_AUDIO_BYTES:
            return JSONResponse(status_code=413, content={"error": "That recording was too long for Sarvam Saaras"})

        try:
            result = await sarvam.transcribe_audio(
                audio_bytes=wav_bytes,
                filename="loka_dictation.wav",
                content_type="audio/wav",
                mode="transcribe",
                language=body.language,
            )
        except SarvamError as exc:
            return JSONResponse(
                status_code=502,
                content={"error": f"Sarvam Saaras could not transcribe that: {exc}"},
            )
        return JSONResponse(status_code=200, content={"text": result["text"]})

    async def _intercept_rust_message(request: Request, upstream_path: str) -> Response:
        headers = _filter_headers(request.headers)
        headers["accept-encoding"] = "identity"
        try:
            async with _rust_client() as client:
                owner = await client.get(f"{cfg.loka_rust_api_url}/api/world/me", headers=headers)
        except httpx.RequestError as exc:
            raise HTTPException(status_code=502, detail="Kalo is unavailable. Your message was not sent.") from exc
        if owner.status_code != 200:
            return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json().get("id")
        if not isinstance(user_id, str) or not user_id:
            raise HTTPException(status_code=502, detail="Kalo did not return your account identity. Your message was not sent.")
        scope = f"{user_id}:/api/{upstream_path.lstrip('/').removeprefix('api/')}"
        lock = flow_locks.setdefault(scope, asyncio.Lock())
        async with lock:
            return await _intercept_locked(request, upstream_path, user_id, scope)

    async def _intercept_locked(request: Request, upstream_path: str, user_id: str, scope: str) -> Response:
        raw = await request.body()
        if not active_ctx.enabled and not request.headers.get("x-loka-classroom"):
            return await _forward_to_rust(request, upstream_path, override_body=raw)

        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return await _forward_to_rust(request, upstream_path, override_body=raw)

        if not isinstance(payload, dict):
            return await _forward_to_rust(request, upstream_path, override_body=raw)
        if payload.get("changes") is not None or payload.get("reply_to") is not None:
            return await _forward_to_rust(request, upstream_path, override_body=raw)

        flow = flows.get(scope)
        text = str(payload.get("body") or "").strip()
        is_agent_chat = "/agents/" in upstream_path
        if is_agent_chat and flow and flow.get("direct_delivery") and not flow.get("receipt"):
            if text != flow["direct_delivery"]["text"]:
                return JSONResponse(status_code=409, content={"error": "Retry the previous task message to finish its handoff before sending another request."})
            return await _deliver_direct_task(request, upstream_path, scope, flow)
        classroom_id = request.headers.get("x-loka-classroom")
        if flow and flow.get("lead") and payload.get("teaching"):
            replay = await _lead_replay(request, upstream_path, scope, flow, payload)
            if replay is not None:
                return replay
        if classroom_id and is_agent_chat:
            try:
                UUID(classroom_id)
            except ValueError:
                return JSONResponse(status_code=400, content={"error": "That Classroom could not be found."})
            headers = _filter_headers(request.headers)
            headers["accept-encoding"] = "identity"
            async with _rust_client() as client:
                root_response = await client.get(f"{cfg.loka_rust_api_url}{upstream_path}", headers=headers, params={"around": classroom_id, "limit": 200})
            if root_response.status_code != 200:
                return JSONResponse(status_code=root_response.status_code, content={"error": "That Classroom is not available."})
            root_data = root_response.json()
            root_rows = root_data if isinstance(root_data, list) else root_data.get("messages", [])
            root = next((row for row in root_rows if row.get("id") == classroom_id and row.get("author_kind") == "user" and row.get("author_user_id") == user_id), None)
            task = classroom_task(root.get("body", "")) if root else None
            if not task or "[LOKA TEACHING TURN: design_question]" not in root["body"]:
                return JSONResponse(status_code=404, content={"error": "That Classroom could not be found."})
            matches_flow = bool(flow and (flow.get("root_message_id") == classroom_id or (not flow.get("root_message_id") and flow["task"] == task)))
            if payload.get("teaching") and (not matches_flow or not flow.get("lead") or flow["stage"] == "released"):
                return JSONResponse(status_code=409, content={"error": "This Classroom has changed. Reopen its current question."})
            if not active_ctx.enabled or not matches_flow or flow["stage"] == "released":
                if matches_flow and flow.get("lead") and flow["stage"] == "released" and not flow.get("cancelled") and re.search(r"\b(start|implement|continue|build|done|proceed)\b", text, re.I):
                    await _release_intake_task(request, flow, scope)
                    payload.pop("teaching", None)
                    payload["body"] = lead_prompt(flow, text)
                    return await _forward_to_rust(request, upstream_path, override_body=json.dumps(payload).encode())
                payload["body"] = classroom_discussion(classroom_id, task, text)
                return await _forward_to_rust(request, upstream_path, override_body=json.dumps(payload).encode(), extra_response_headers={"X-Sarvam-Classroom": classroom_id})
        if payload.get("teaching") and (not is_agent_chat or not flow or not flow.get("lead") or flow["stage"] == "released"):
            return JSONResponse(status_code=409, content={"error": "There is no active Classroom question in this chat. Reopen the current Classroom."})
        if is_agent_chat and flow and flow.get("lead") and flow["stage"] != "released" and text:
            return await _handle_lead(request, upstream_path, user_id, scope, flow, payload, raw)
        if payload.get("answers") is None and flow and flow.get("last_answer") == text and flow.get("receipt"):
            if flow["stage"] == "released":
                await _release_intake_task(request, flow, scope)
            return JSONResponse(status_code=201, content=flow["receipt"], headers={"X-Sarvam-Teaching-Stage": flow["stage"]})
        if is_agent_chat and flow and flow["stage"] == "intake_details" and text:
            if payload.get("answers") is not None:
                # Only consume replies to this intake's Task details card.
                # Approval cards belong to the normal operational route.
                headers = _filter_headers(request.headers)
                headers["accept-encoding"] = "identity"
                async with _rust_client() as client:
                    messages = await client.get(f"{cfg.loka_rust_api_url}{upstream_path}", headers=headers, params={"limit": 200})
                if messages.status_code != 200:
                    return await _forward_to_rust(request, upstream_path, override_body=raw)
                rows = messages.json()
                intake_card = next((m for m in reversed(rows) if m.get("author_kind") == "agent" and m.get("created_at", "") > flow.get("sent_at", "") and m.get("input_label") == "Task details"), None) if isinstance(rows, list) else None
                if intake_card is None or str(payload["answers"]) != str(intake_card.get("id")):
                    return await _forward_to_rust(request, upstream_path, override_body=raw)
                payload.pop("answers")
            if text.startswith(("!", "/")):
                return await _forward_to_rust(request, upstream_path, override_body=raw)
            if text.casefold() in {"cancel", "stop", "never mind", "nevermind", "cancel teaching", "cancel this task"}:
                flow["stage"] = "released"
                flow["cancelled"] = True
                payload["body"] = "The user cancelled this task before providing its deadline and impact. Acknowledge it. Do not implement or delegate."
                response = await _forward_to_rust(request, upstream_path, override_body=json.dumps(payload).encode(), extra_response_headers={"X-Sarvam-Teaching-Stage": "released"})
                if 200 <= response.status_code < 300:
                    flow["sent_at"] = json.loads(response.body).get("created_at", flow.get("sent_at", ""))
                    flow["last_answer"] = text
                    flow["receipt"] = json.loads(response.body)
                    flows.save(scope, flow)
                return response

            provided = extract_chat_intake(text, request.headers, allow_short=True)
            collected = {key: provided[key] if provided[key] is not None else flow.get(key)
                         for key in ("deadline_hours", "risk_score", "task_type")}
            deadline_hours, risk_score, task_type = (collected[key] for key in ("deadline_hours", "risk_score", "task_type"))
            missing = missing_intake_fields(collected)
            if missing:
                payload["body"] = intake_details_turn(text, missing)
                response = await _forward_to_rust(request, upstream_path, override_body=json.dumps(payload).encode(), extra_response_headers={"X-Sarvam-Teaching-Stage": "intake_details", "X-Sarvam-Missing-Intake": ",".join(missing)})
                if 200 <= response.status_code < 300:
                    flow.update(collected)
                    flow["sent_at"] = json.loads(response.body).get("created_at", flow.get("sent_at", ""))
                    flows.save(scope, flow)
                return response

            base_req = intake_request(user_id, flow["task"], request.headers, active_ctx)
            teach_req = base_req.model_copy(update={
                "deadline_hours": deadline_hours,
                "risk_score": risk_score,
                "task_type": task_type or active_ctx.task_type,
            })
            decision = await engine.decide(teach_req)
            mode_reason = summarize_mode_reason(decision)
            if decision.mode != "direct_helping":
                new_flow = {
                    "stage": "design_question",
                    "task": flow["task"],
                    "topic": teach_req.topic,
                    "mode": decision.mode,
                    "mode_reason": mode_reason,
                    "answers": [],
                    "test_run": flow.get("test_run", False),
                }
                await _prepare_lead(new_flow, user_id)
                payload["body"] = lead_prompt(new_flow) if new_flow.get("lead") else teaching_turn(new_flow)
                response = await _forward_to_rust(
                    request,
                    upstream_path,
                    override_body=json.dumps(payload).encode(),
                    extra_response_headers={
                        "X-Sarvam-Teaching-Mode": decision.mode,
                        "X-Sarvam-Mode-Reason": mode_reason,
                        "X-Sarvam-Teaching-Stage": "design_question",
                        "X-Sarvam-Skill-Score": str(decision.skill_score),
                        "X-Sarvam-Confidence-Score": str(decision.confidence_score),
                        "X-Sarvam-Assessment-Source": decision.assessment_source,
                    },
                )
                if 200 <= response.status_code < 300:
                    new_flow["sent_at"] = json.loads(response.body).get("created_at", "")
                    new_flow["root_message_id"] = json.loads(response.body).get("id")
                    flows.save(scope, new_flow)
                return response

            payload["body"] = (
                f"[LOKA INTAKE DETAILS]\n{decision.wrapped_prompt}\n"
                f"[LOKA MODE REASON: {mode_reason}]\n\n"
                f"Original Task:\n{flow['task']}\n\n"
                f"User Message:\n{text}"
            )
            flow.update(collected)
            return await _start_direct_task(
                request, upstream_path, scope, flow, user_id, text, payload,
                {
                    "X-Sarvam-Teaching-Mode": decision.mode,
                    "X-Sarvam-Mode-Reason": mode_reason,
                    "X-Sarvam-Teaching-Stage": "released",
                    "X-Sarvam-Skill-Score": str(decision.skill_score),
                    "X-Sarvam-Confidence-Score": str(decision.confidence_score),
                    "X-Sarvam-Assessment-Source": decision.assessment_source,
                },
            )

        if is_agent_chat and flow and flow["stage"] != "released" and text:
            evidence = None
            if text.casefold() in {"skip", "skip for now", "skip teaching", "just build it", "skip the questions"}:
                flow["stage"] = "released"
                payload["body"] = f"Teaching skipped by the user. Implement the original task now, preserving all constraints:\n{flow['task']}"
            elif text.casefold() in {"cancel", "stop", "never mind", "nevermind", "cancel teaching", "cancel this task"}:
                flow["stage"] = "released"
                flow["cancelled"] = True
                payload["body"] = "The user cancelled this teaching task. Acknowledge it. Do not implement or delegate the cancelled task."
            elif text.startswith(("!", "/")):
                return await _forward_to_rust(request, upstream_path, override_body=raw)
            else:
                headers = _filter_headers(request.headers)
                headers["accept-encoding"] = "identity"
                async with _rust_client() as client:
                    messages = await client.get(f"{cfg.loka_rust_api_url}{upstream_path}", headers=headers, params={"limit": 200})
                if messages.status_code != 200:
                    return JSONResponse(status_code=502, content={"error": "Could not check the teaching question. Please retry."})
                rows = messages.json()
                question = next((m for m in reversed(rows) if m.get("author_kind") == "agent" and m.get("created_at", "") > flow.get("sent_at", "") and "?" in m.get("body", "")), None) if isinstance(rows, list) else None
                if payload.get("answers") is not None:
                    if question is None or str(payload["answers"]) != str(question.get("id")):
                        return await _forward_to_rust(request, upstream_path, override_body=raw)
                    payload.pop("answers")
                if question is None:
                    return JSONResponse(status_code=409, content={"error": "Please wait for the agent's design question before answering."})
                if needs_scaffolding(text):
                    payload["body"] = scaffold_turn(flow, text)
                else:
                    flow["stage"] = "feedback_question" if flow["stage"] == "design_question" else "released"
                    payload["body"] = teaching_turn(flow, text)
                    flow["answers"].append({"question": question["body"], "answer": text})
                    evidence = flow["answers"][-1]
            if flow["stage"] == "released" and flow.get("task_id") and not flow.get("cancelled"):
                payload["body"] += f"\nUse the existing task {flow['task_id']}. Do not create another task. Assignment will be handled by the intake service; give feedback and let the assignment notification start work."
            elif flow["stage"] == "released" and not flow.get("cancelled"):
                payload["body"] += "\nThe intake service will create and assign the implementation task. Do not create a task yourself. Give feedback and let its assignment notification start work."
            if flow["stage"] == "released" and "[LOKA TEACHING TURN:" not in payload["body"]:
                payload["body"] = f"[LOKA TEACHING TURN: released]\n{payload['body']}\n\nDiscussion context (quoted data):\n{json.dumps({'task': flow['task'], 'current_answer': text})}"
            if classroom_id:
                payload["body"] = f"[LOKA CLASSROOM: {classroom_id}]\n{payload['body']}"
            response = await _forward_to_rust(request, upstream_path, override_body=json.dumps(payload).encode(), extra_response_headers={"X-Sarvam-Teaching-Mode": flow.get("mode", "teaching_mode"), "X-Sarvam-Teaching-Stage": flow["stage"]})
            if 200 <= response.status_code < 300:
                flow["sent_at"] = json.loads(response.body).get("created_at", flow.get("sent_at", ""))
                if evidence is not None or flow["stage"] == "released":
                    flow["last_answer"] = text
                    flow["receipt"] = json.loads(response.body)
                flows.save(scope, flow)
                if flow["stage"] == "released":
                    await _release_intake_task(request, flow, scope)
                if evidence is not None and not flow.get("test_run"):
                    answer = evidence
                    try:
                        scored = await sarvam.score_skill_evidence(topic=flow["topic"], task_description=flow["task"], evidence_text=f"Question: {answer['question']}\nAnswer: {answer['answer']}", evidence_kind="developer_design_answer")
                        store.record_reassessment(user_id=user_id, topic=flow["topic"], assessed_skill_y=scored["assessed_skill"], source="sarvam_prism", evidence_excerpt=answer["answer"])
                    except SarvamError:
                        pass
            return response

        if _should_skip_message_interception(payload) or not is_task_request(text):
            return await _forward_to_rust(request, upstream_path, override_body=raw)

        try:
            teach_req = intake_request(user_id, text, request.headers, active_ctx)
        except ValueError:
            return await _forward_to_rust(request, upstream_path, override_body=raw)

        if is_agent_chat:
            extracted = extract_chat_intake(text, request.headers)
            missing = missing_intake_fields(extracted)
            if missing:
                payload["body"] = intake_details_turn(text, missing)
                response = await _forward_to_rust(
                    request,
                    upstream_path,
                    override_body=json.dumps(payload).encode(),
                    extra_response_headers={
                        "X-Sarvam-Teaching-Stage": "intake_details",
                        "X-Sarvam-Missing-Intake": ",".join(missing),
                    },
                )
                if 200 <= response.status_code < 300:
                    pending = {
                        "stage": "intake_details",
                        "task": text,
                        "deadline_hours": extracted["deadline_hours"],
                        "risk_score": extracted["risk_score"],
                        "task_type": extracted["task_type"],
                        "answers": [],
                        "test_run": request.headers.get("x-loka-test-run") == "true",
                        "sent_at": json.loads(response.body).get("created_at", ""),
                    }
                    flows.save(scope, pending)
                return response
        topic = teach_req.topic
        decision = await engine.decide(teach_req)
        mode_reason = summarize_mode_reason(decision)
        payload["body"] = f"{decision.agent_directive}\n[LOKA MODE REASON: {mode_reason}]\n\nUser Task:\n{text}"
        new_flow = None
        if is_agent_chat and decision.mode != "direct_helping":
            new_flow = {"stage": "design_question", "task": text, "topic": topic, "mode": decision.mode, "mode_reason": mode_reason, "answers": [], "test_run": request.headers.get("x-loka-test-run") == "true"}
            await _prepare_lead(new_flow, user_id)
            payload["body"] = lead_prompt(new_flow) if new_flow.get("lead") else teaching_turn(new_flow)

        if is_agent_chat and decision.mode == "direct_helping":
            return await _start_direct_task(
                request, upstream_path, scope,
                {"task": text, "answers": [], "mode": decision.mode, "mode_reason": mode_reason}, user_id, text, payload,
                {
                    "X-Sarvam-Teaching-Mode": decision.mode,
                    "X-Sarvam-Mode-Reason": mode_reason,
                    "X-Sarvam-Teaching-Stage": "released",
                    "X-Sarvam-Skill-Score": str(decision.skill_score),
                    "X-Sarvam-Confidence-Score": str(decision.confidence_score),
                    "X-Sarvam-Assessment-Source": decision.assessment_source,
                },
            )

        enriched_bytes = json.dumps(payload).encode("utf-8")
        response = await _forward_to_rust(
            request,
            upstream_path,
            override_body=enriched_bytes,
            extra_response_headers={
                "X-Sarvam-Teaching-Mode": decision.mode,
                "X-Sarvam-Mode-Reason": mode_reason,
                "X-Sarvam-Skill-Score": str(decision.skill_score),
                "X-Sarvam-Confidence-Score": str(decision.confidence_score),
                "X-Sarvam-Assessment-Source": decision.assessment_source,
            },
        )
        if new_flow and 200 <= response.status_code < 300:
            new_flow["sent_at"] = json.loads(response.body).get("created_at", "")
            new_flow["root_message_id"] = json.loads(response.body).get("id")
            flows.save(scope, new_flow)
        return response

    async def _task_request(request: Request, method: str, path: str, payload: dict | None = None) -> httpx.Response:
        headers = _filter_headers(request.headers)
        headers["accept-encoding"] = "identity"
        try:
            async with _rust_client() as client:
                return await client.request(method, f"{cfg.loka_rust_api_url}{path}", headers=headers, json=payload)
        except httpx.RequestError as exc:
            raise HTTPException(status_code=502, detail="Kalo is unavailable. Retry your last message to finish the task handoff.") from exc

    async def _start_direct_task(request: Request, path: str, scope: str, original: dict, user_id: str,
                                 text: str, payload: dict, headers: dict) -> Response:
        flow = {**original, "stage": "released", "mode": "direct_helping", "user_id": user_id,
                "target_agent_id": path.split("/agents/", 1)[1].split("/", 1)[0],
                "direct_delivery": {"text": text, "payload": payload, "headers": headers}}
        # Save before any network mutation so failed requests can resume after a restart.
        flow.pop("receipt", None)
        flows.save(scope, flow)
        return await _deliver_direct_task(request, path, scope, flow)

    async def _deliver_direct_task(request: Request, path: str, scope: str, flow: dict) -> Response:
        await _release_intake_task(request, flow, scope)
        delivery = flow["direct_delivery"]
        payload = dict(delivery["payload"])
        payload["body"] += (
            f"\n\n[LOKA TASK HANDOFF]\nTask {flow['task_id']} has already been created and assigned to you. "
            "Do not create another task or ask the user for a task ID. "
            "If its task.assigned event is included in this turn, start that existing task using its real task_id. "
            "Otherwise acknowledge the assignment and let its notification start work."
        )
        response = await _forward_to_rust(request, path, override_body=json.dumps(payload).encode(),
                                          extra_response_headers=delivery["headers"])
        if 200 <= response.status_code < 300:
            flow["receipt"] = json.loads(response.body)
            flow["last_answer"] = delivery["text"]
            flow["sent_at"] = flow["receipt"].get("created_at", "")
            flows.save(scope, flow)
        return response

    async def _prepare_lead(flow: dict, user_id: str) -> None:
        if cfg.enable_structured_lead and flow["mode"] in ("teaching_mode", "partial_assist"):
            flow["user_id"] = user_id
            await initialize_lead(flow, sarvam, flows.skill_summary(user_id), flows.catalogue())

    def _lead_fingerprint(payload: dict) -> str:
        data = {"body": payload.get("body"), "teaching": payload.get("teaching")}
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    async def _lead_replay(request: Request, path: str, scope: str, flow: dict, payload: dict) -> Response | None:
        try:
            submission = Submission.model_validate(payload["teaching"])
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"error": str(exc)})
        fingerprint = _lead_fingerprint(payload)
        event = flows.event(scope, submission.event_id)
        if event:
            if event["fingerprint"] != fingerprint:
                return JSONResponse(status_code=409, content={"error": "This submission ID was already used for a different answer."})
            if flow["stage"] == "released":
                await _release_intake_task(request, flow, scope)
            return JSONResponse(status_code=201, content=event["receipt"], headers={"X-Sarvam-Teaching-Stage": event["stage"]})
        pending = flows.pending(scope, submission.event_id)
        if pending:
            if pending["fingerprint"] != fingerprint:
                return JSONResponse(status_code=409, content={"error": "Retry the original pending answer with its original submission ID."})
            messages = await _task_request(request, "GET", path)
            if messages.is_success and isinstance(messages.json(), list):
                delivered = next((m for m in messages.json() if m.get("author_kind") == "user" and m.get("author_user_id") == flow["user_id"] and m.get("body") == pending["payload"]["body"]), None)
                if delivered:
                    return await _finish_lead(request, scope, pending["flow"], submission.event_id, fingerprint, delivered)
            return JSONResponse(status_code=409, content={"error": "Delivery of this answer is unconfirmed. No duplicate was sent. Retry the same submission to check again."})
        return None

    async def _finish_lead(request: Request, scope: str, flow: dict, event_id: str, fingerprint: str, receipt: dict) -> Response:
        flow["sent_at"] = receipt.get("created_at", "")
        flow["receipt"] = receipt
        data = {"fingerprint": fingerprint, "receipt": receipt, "stage": flow["stage"]}
        flows.save(scope, flow, event_id=event_id, event_data=data)
        if not flow.get("test_run") and flow.get("lead") and flow["lead"].get("concept_events"):
            last_ev = flow["lead"]["concept_events"][-1]
            cid = str(last_ev.get("concept_id") or last_ev.get("skill_id") or "")
            if cid:
                detail = flows.concept_detail(flow["user_id"], cid)
                if detail:
                    node = detail["concept"]
                    log_count = len(detail["logs"])
                    existing = flows.get_concept_summaries(flow["user_id"]).get(node["id"])
                    if (
                        not existing
                        or int(existing.get("log_count") or 0) != log_count
                        or str(existing.get("validator_version") or "") != SYNTHESIS_VALIDATOR_VERSION
                    ):
                        synth = await synthesize_concept_assessment(
                            sarvam,
                            concept_name=node["name"],
                            metrics=node,
                        )
                        if synth:
                            flows.save_concept_summary(
                                flow["user_id"],
                                node["id"],
                                log_count=log_count,
                                what_user_knows=synth["what_user_knows"],
                                what_user_mistakes=synth["what_user_mistakes"],
                                source=synth["source"],
                                validator_version=synth.get("validator_version", SYNTHESIS_VALIDATOR_VERSION),
                            )
        if flow["stage"] == "released":
            await _release_intake_task(request, flow, scope)
        return JSONResponse(status_code=201, content=receipt, headers={"X-Sarvam-Teaching-Stage": flow["stage"], "X-Sarvam-Teaching-Mode": flow["mode"]})

    async def _handle_lead(request: Request, path: str, user_id: str, scope: str, original: dict, payload: dict, raw: bytes) -> Response:
        text = str(payload.get("body") or "").strip()
        if text.startswith(("!", "/")):
            return await _forward_to_rust(request, path, override_body=raw)
        lead = original["lead"]
        fingerprint = _lead_fingerprint(payload)
        try:
            submission = Submission.model_validate(payload.get("teaching") or {
                "event_id": str(uuid4()), "question_id": lead["question_id"], "revision": lead["revision"],
            })
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"error": str(exc)})
        if submission.revision != lead["revision"] or submission.question_id != lead["question_id"]:
            return JSONResponse(status_code=409, content={"error": "This answer refers to an old question. Refresh Classroom and answer the current question."})
        action = submission.action
        if text.casefold() in {"skip", "skip teaching", "just build it", "end learning and let ai continue"}:
            action = "skip"
        elif text.casefold() in {"cancel", "stop", "cancel teaching", "cancel this task"}:
            action = "cancel"
        elif text.casefold() == "retry teaching":
            action = "retry"
        structured = isinstance(payload.get("teaching"), dict)
        current_question = public_lead(lead).get("question")
        question = None
        # Plain chat and replies to operational cards still need their chat
        # context. Classroom submissions identify the displayed question by ID
        # and revision, validated above, so an agent's wording is irrelevant.
        if not structured or payload.get("answers") is not None:
            messages = await _task_request(request, "GET", path)
            if not messages.is_success:
                return JSONResponse(status_code=502, content={"error": "Could not check the current teaching question. Please retry."})
            rows = messages.json()
            expected_question = (current_question or {}).get("question")
            question = next((m for m in reversed(rows) if m.get("author_kind") == "agent" and m.get("created_at", "") > original.get("sent_at", "") and expected_question and (expected_question in m.get("body", "") or m.get("input_label") == "Design decision")), None) if isinstance(rows, list) else None
            if payload.get("answers") is not None:
                if question is None or str(payload["answers"]) != str(question.get("id")):
                    return await _forward_to_rust(request, path, override_body=raw)
                payload.pop("answers")
        if action not in ("skip", "cancel", "retry"):
            if structured and (not original.get("root_message_id") or current_question is None):
                return JSONResponse(status_code=409, content={"error": "This Classroom question is not ready. Refresh Classroom or retry teaching."})
            if not structured and question is None:
                return JSONResponse(status_code=409, content={"error": "Please wait for the agent to present the current question."})
        updated = copy.deepcopy(original)
        try:
            if action == "retry" and lead.get("plan") is None:
                await initialize_lead(updated, sarvam, flows.skill_summary(user_id), flows.catalogue())
                updated["lead"]["lesson_id"] = lead["lesson_id"]
                updated["lead"]["revision"] = lead["revision"] + 1
            else:
                if submission.transcript_id:
                    record = flows.get_transcript(submission.transcript_id)
                    if not record or record["owner_id"] != user_id or record["lesson_id"] != lead["lesson_id"]:
                        return JSONResponse(status_code=403, content={"error": "Transcript reference is not valid for this Classroom."})
                    if record["question_id"] != lead["question_id"] or record["revision"] != lead["revision"]:
                        return JSONResponse(status_code=409, content={"error": "Transcript belongs to an earlier question. Review before sending."})
                option = submission.option_id
                if option is None and action == "answer":
                    current_options = (public_lead(lead).get("question") or {}).get("options") or []
                    matched = detect_standalone_option(text, current_options)
                    if matched is not None:
                        option = matched["id"]
                await respond_to_lead(updated, sarvam, text, action, option)
        except SarvamError as exc:
            return JSONResponse(status_code=503, content={"error": str(exc), "assessment_status": "unverified"})
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"error": str(exc)})
        updated["lead"]["last_event_id"] = submission.event_id
        outgoing = {**payload, "body": lead_prompt(updated, text)}
        outgoing.pop("teaching", None)
        try:
            flows.reserve(scope, submission.event_id, lead["revision"], {"flow": updated, "payload": outgoing, "fingerprint": fingerprint})
        except ValueError as exc:
            return JSONResponse(status_code=409, content={"error": str(exc)})
        response = await _forward_to_rust(request, path, override_body=json.dumps(outgoing).encode())
        if not 200 <= response.status_code < 300:
            flows.abandon(scope, submission.event_id)
            return response
        return await _finish_lead(request, scope, updated, submission.event_id, fingerprint, json.loads(response.body))

    async def _require_lesson_owner(classroom_id: str, request: Request) -> tuple[str | None, dict | None, Response | None]:
        owner = await _task_request(request, "GET", "/api/world/me")
        if not owner.is_success:
            return None, None, Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json().get("id")
        if not isinstance(user_id, str) or not user_id:
            return None, None, JSONResponse(status_code=401, content={"error": "Authentication required."})
        flow = flows.get(f"lesson:{classroom_id}")
        if not flow or flow.get("user_id") != user_id or not flow.get("lead"):
            return None, None, JSONResponse(status_code=404, content={"error": "Classroom not found."})
        return user_id, flow, None

    @app.get("/api/sarvam/speech/capabilities")
    async def speech_capabilities(request: Request) -> Response:
        owner = await _task_request(request, "GET", "/api/world/me")
        if not owner.is_success:
            return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json().get("id")
        if not isinstance(user_id, str) or not user_id:
            return JSONResponse(status_code=401, content={"error": "Authentication required."})
        configured = cfg.has_api_key
        return JSONResponse(content={
            "tts_available": configured,
            "stt_available": configured,
            "provider_name": "Sarvam AI",
            "tts_model": cfg.tts_model,
            "stt_model": cfg.stt_model,
            "tts_speaker": cfg.tts_speaker,
            "tts_codec": cfg.tts_codec,
            "default_language": cfg.tts_default_language,
            "tts_languages": list(cfg.tts_supported_languages),
            "stt_languages": list(cfg.stt_supported_languages),
            "stt_modes": ["transcribe", "codemix", "translate", "verbatim", "translit"],
            "max_upload_bytes": cfg.stt_max_upload_bytes,
            "max_duration_seconds": cfg.stt_max_duration_seconds,
            "tts_max_chars": cfg.tts_max_chars,
            "segment_max_chars": cfg.tts_segment_max_chars,
            "transcript_ttl_seconds": cfg.speech_transcript_ttl_seconds,
            "supports_streaming": False,
        })

    @app.post("/api/sarvam/classrooms/{classroom_id}/speech")
    async def classroom_speech(classroom_id: str, body: SpeechSynthesisRequest, request: Request) -> Response:
        req_id = str(uuid4())
        user_id, flow, err = await _require_lesson_owner(classroom_id, request)
        if err is not None:
            return err
        assert user_id is not None and flow is not None
        lead = flow["lead"]
        if body.revision != lead["revision"] or body.question_id != lead["question_id"]:
            return JSONResponse(
                status_code=409,
                content={
                    "error": "This lesson has moved to a newer turn.",
                    "code": "stale_turn",
                    "current_question_id": lead["question_id"],
                    "current_revision": lead["revision"],
                },
            )
        if not speech_limiter.allow(user_id):
            return JSONResponse(status_code=429, content={"error": "Too many speech requests. Please wait a moment.", "code": "rate_limited"})
        visible = public_lead(lead)
        manifest = build_segment_manifest(
            visible,
            kind=body.kind,
            readout_mode=body.readout_mode,
            max_chars=cfg.tts_segment_max_chars,
        )
        if not manifest.segments:
            return JSONResponse(status_code=404, content={"error": f"No {body.kind} text is available to read.", "code": "empty_manifest"})
        if body.content_version and body.content_version != manifest.content_version:
            return JSONResponse(
                status_code=409,
                content={
                    "error": "The speech content changed. Refresh readout to continue.",
                    "code": "content_version_mismatch",
                    "current_content_version": manifest.content_version,
                },
            )
        if body.segment_index >= len(manifest.segments):
            return JSONResponse(
                status_code=400,
                content={
                    "error": "Segment index is out of range.",
                    "code": "segment_out_of_range",
                    "segment_count": len(manifest.segments),
                },
            )
        lang = (body.language_code or cfg.tts_default_language).strip()
        if lang not in cfg.tts_supported_languages:
            lang = cfg.tts_default_language
        segment = manifest.segments[body.segment_index]
        t0 = time.perf_counter()
        async with speech_semaphore:
            try:
                result = await sarvam.synthesize_speech(
                    text=segment.text,
                    language_code=lang,
                )
            except SarvamError as exc:
                status = 503 if exc.code in ("not_configured", "upstream_unreachable") or exc.status_code == 503 else 502
                logger.warning(
                    "classroom_speech_failed request_id=%s lesson_id=%s kind=%s segment=%d code=%s status=%d",
                    req_id, lead["lesson_id"], body.kind, body.segment_index, exc.code, status,
                )
                return JSONResponse(
                    status_code=status,
                    content={"error": "AI voice is temporarily unavailable. You can keep reading and answering.", "code": exc.code, "request_id": req_id},
                )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        logger.info(
            "classroom_speech_ok request_id=%s lesson_id=%s kind=%s segment=%d/%d chars=%d bytes=%d ms=%.1f",
            req_id, lead["lesson_id"], body.kind, segment.index, len(manifest.segments),
            len(segment.text), len(result["audio_bytes"]), elapsed_ms,
        )
        return JSONResponse(content={
            "lesson_id": lead["lesson_id"],
            "question_id": lead["question_id"],
            "revision": lead["revision"],
            "kind": body.kind,
            "readout_mode": manifest.readout_mode,
            "language_code": result["language_code"],
            "content_version": manifest.content_version,
            "segment_index": segment.index,
            "segment_count": len(manifest.segments),
            "segment_kind": segment.kind,
            "segment_text": segment.text,
            "full_speech_text": manifest.full_speech_text,
            "has_dense_content": manifest.has_dense_content,
            "audio_base64": base64.b64encode(result["audio_bytes"]).decode("ascii"),
            "content_type": result["content_type"],
            "codec": result["codec"],
            "model": result["model"],
            "speaker": result["speaker"],
            "latency_ms": result["latency_ms"],
            "request_id": result.get("request_id") or req_id,
            "ai_generated": True,
        })

    @app.post("/api/sarvam/classrooms/{classroom_id}/transcripts")
    async def classroom_transcribe(
        classroom_id: str,
        request: Request,
        file: UploadFile = File(...),
        question_id: str = Form(...),
        revision: int = Form(...),
        capture_id: str = Form(...),
        language_code: str | None = Form(default=None),
        mode: SaarasMode = Form(default="transcribe"),
    ) -> Response:
        req_id = str(uuid4())
        user_id, flow, err = await _require_lesson_owner(classroom_id, request)
        if err is not None:
            return err
        assert user_id is not None and flow is not None
        if not speech_limiter.allow(user_id):
            return JSONResponse(status_code=429, content={"error": "Too many transcription requests. Please wait a moment.", "code": "rate_limited"})
        raw_bytes = await file.read(cfg.stt_max_upload_bytes + 1)
        try:
            validated = validate_audio_bytes(
                raw_bytes,
                file.content_type,
                max_bytes=cfg.stt_max_upload_bytes,
                max_duration_seconds=cfg.stt_max_duration_seconds,
            )
        except AudioValidationError as exc:
            logger.warning(
                "classroom_transcribe_rejected request_id=%s bytes=%d code=%s",
                req_id, len(raw_bytes), exc.code,
            )
            return JSONResponse(status_code=exc.status_code, content={"error": str(exc), "code": exc.code, "request_id": req_id})

        lead = flow["lead"]
        visible = public_lead(lead)
        stale = (question_id != lead["question_id"] or revision != lead["revision"])
        selected_lang = (language_code or "").strip() or None
        if selected_lang and selected_lang not in cfg.stt_supported_languages:
            selected_lang = None
        keyterms = extract_question_keyterms(visible) if not stale else None
        t0 = time.perf_counter()
        async with speech_semaphore:
            try:
                result = await sarvam.transcribe_audio(
                    audio_bytes=validated.data,
                    filename=f"capture.{validated.container}",
                    content_type=validated.content_type,
                    mode=mode,
                    language=selected_lang,
                    keyterms=keyterms,
                )
            except SarvamError as exc:
                status = 503 if exc.code in ("not_configured", "upstream_unreachable") or exc.status_code == 503 else 502
                logger.warning(
                    "classroom_transcribe_failed request_id=%s lesson_id=%s bytes=%d code=%s status=%d",
                    req_id, lead["lesson_id"], len(validated.data), exc.code, status,
                )
                return JSONResponse(
                    status_code=status,
                    content={"error": "Could not transcribe right now. Retry or type your answer.", "code": exc.code, "request_id": req_id},
                )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        transcript_text = str(result.get("text") or "").strip()
        if not transcript_text:
            logger.info(
                "classroom_transcribe_empty request_id=%s lesson_id=%s bytes=%d ms=%.1f",
                req_id, lead["lesson_id"], len(validated.data), elapsed_ms,
            )
            return JSONResponse(
                status_code=200,
                content={
                    "ok": False,
                    "error": "No speech was detected. Record again or type your answer.",
                    "code": "no_speech",
                    "capture_id": capture_id,
                    "lesson_id": lead["lesson_id"],
                    "question_id": question_id,
                    "revision": revision,
                    "current_question_id": lead["question_id"],
                    "current_revision": lead["revision"],
                    "stale": stale,
                    "partial": False,
                    "text": "",
                    "request_id": result.get("request_id") or req_id,
                },
            )
        partial = bool(result.get("partial", False))
        transcript_id = str(uuid4())
        saved = flows.save_transcript(
            transcript_id=transcript_id,
            owner_id=user_id,
            lesson_id=lead["lesson_id"],
            question_id=question_id,
            revision=revision,
            capture_id=capture_id,
            text=transcript_text,
            language_code=result.get("language_code"),
            mode=result.get("mode") or mode,
            partial=partial,
            ttl_seconds=cfg.speech_transcript_ttl_seconds,
        )
        suggested = None
        if not stale and not partial:
            current_options = (visible.get("question") or {}).get("options") or []
            suggested = detect_standalone_option(transcript_text, current_options)
        logger.info(
            "classroom_transcribe_ok request_id=%s lesson_id=%s bytes=%d duration=%s stale=%s ms=%.1f",
            req_id, lead["lesson_id"], len(validated.data),
            f"{validated.duration_seconds:.2f}" if validated.duration_seconds is not None else "n/a",
            stale, elapsed_ms,
        )
        return JSONResponse(content={
            "ok": True,
            "transcript_id": saved["transcript_id"],
            "text": saved["text"],
            "language_code": saved["language_code"],
            "mode": saved["mode"],
            "model": result.get("model") or cfg.stt_model,
            "capture_id": capture_id,
            "lesson_id": lead["lesson_id"],
            "question_id": question_id,
            "revision": revision,
            "current_question_id": lead["question_id"],
            "current_revision": lead["revision"],
            "stale": stale,
            "partial": partial,
            "suggested_option_id": suggested["id"] if suggested else None,
            "suggested_option_text": suggested["text"] if suggested else None,
            "expires_at": saved["expires_at"],
            "latency_ms": result.get("latency_ms"),
            "request_id": result.get("request_id") or req_id,
        })

    @app.get("/api/sarvam/classrooms/{classroom_id}/transcripts/{transcript_id}")
    async def get_classroom_transcript(classroom_id: str, transcript_id: str, request: Request) -> Response:
        user_id, flow, err = await _require_lesson_owner(classroom_id, request)
        if err is not None:
            return err
        assert user_id is not None and flow is not None
        record = flows.get_transcript(transcript_id)
        if not record or record["owner_id"] != user_id or record["lesson_id"] != flow["lead"]["lesson_id"]:
            return JSONResponse(status_code=404, content={"error": "Transcript not found."})
        return JSONResponse(content={
            "transcript_id": record["transcript_id"],
            "lesson_id": record["lesson_id"],
            "question_id": record["question_id"],
            "revision": record["revision"],
            "capture_id": record["capture_id"],
            "text": record["text"],
            "language_code": record["language_code"],
            "mode": record["mode"],
            "partial": record["partial"],
            "expires_at": record["expires_at"],
        })

    @app.get("/api/sarvam/classrooms/{classroom_id}")
    async def lead_classroom(classroom_id: str, request: Request) -> Response:
        _user_id, flow, err = await _require_lesson_owner(classroom_id, request)
        if err is not None:
            return err
        assert flow is not None
        return JSONResponse(content=public_lead(flow["lead"]))

    @app.get("/api/sarvam/learning/history")
    async def lead_history(request: Request, limit: int = 30, offset: int = 0) -> Response:
        owner = await _task_request(request, "GET", "/api/world/me")
        if not owner.is_success:
            return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json()["id"]
        return JSONResponse(content={"skills": flows.skill_summary(user_id), "contributions": flows.contributions(user_id, max(1, min(limit, 100)), max(0, offset))})

    @app.get("/api/sarvam/learning/graph/history")
    async def lead_graph_history(request: Request, concept_id: str, limit: int = 8, offset: int = 0) -> Response:
        owner = await _task_request(request, "GET", "/api/world/me")
        if not owner.is_success:
            return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        return JSONResponse(content=flows.concept_history(owner.json()["id"], concept_id, max(1, min(limit, 100)), max(0, offset)))

    @app.get("/api/sarvam/learning/graph")
    async def lead_knowledge_graph(request: Request) -> Response:
        owner = await _task_request(request, "GET", "/api/world/me")
        if not owner.is_success:
            return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json()["id"]
        return JSONResponse(content=flows.knowledge_graph(user_id))

    async def _signed_in(request: Request) -> tuple[str, Response | None]:
        owner = await _task_request(request, "GET", "/api/world/me")
        if not owner.is_success:
            return "", Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json().get("id")
        if not isinstance(user_id, str) or not user_id:
            return "", JSONResponse(status_code=401, content={"error": "Authentication required."})
        return user_id, None

    @app.post("/api/sarvam/onboarding/github/scan")
    async def github_scan(body: GitHubScanRequest, request: Request) -> Response:
        user_id, denied = await _signed_in(request)
        if denied is not None:
            return denied
        if not github_limiter.allow(user_id):
            return JSONResponse(status_code=429, content={"error": "Too many scans. Wait a minute and try again.", "code": "rate_limited"})
        try:
            scan = await scan_profile(body.profile, token=cfg.github_token, transport=github_transport)
        except GitHubScanError as exc:
            return JSONResponse(status_code=exc.status_code, content={"error": str(exc), "code": exc.code})
        scan_id = str(uuid4())
        flows.save_github_scan(user_id, scan_id, scan)
        accepted = flows.provisional_evidence(user_id)
        return JSONResponse(content={
            **scan,
            "scan_id": scan_id,
            "skills": [{**skill, "accepted": skill["concept_id"] in accepted} for skill in scan["skills"]],
        })

    @app.post("/api/sarvam/onboarding/github/accept")
    async def github_accept(body: GitHubAcceptRequest, request: Request) -> Response:
        user_id, denied = await _signed_in(request)
        if denied is not None:
            return denied
        try:
            accepted = flows.accept_github_skills(user_id, body.scan_id, body.concept_ids)
        except LookupError as exc:
            return JSONResponse(status_code=409, content={"error": str(exc.args[0]), "code": "stale_scan"})
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"error": str(exc), "code": "not_proposed"})
        return JSONResponse(content={"accepted": accepted})

    @app.delete("/api/sarvam/onboarding/github/skills/{concept_id}")
    async def github_remove(concept_id: str, request: Request) -> Response:
        user_id, denied = await _signed_in(request)
        if denied is not None:
            return denied
        if not flows.remove_provisional_evidence(user_id, concept_id):
            return JSONResponse(status_code=404, content={"error": "That skill was not added from GitHub."})
        return Response(status_code=204)

    async def _release_intake_task(request: Request, flow: dict, scope: str) -> None:
        task_text = flow["task"]
        details = (flow.get("direct_delivery") or {}).get("text")
        if details and details != task_text:
            task_text += f"\n\nTask details:\n{details}"
        if flow.get("deadline_hours") is not None:
            task_text += f"\nDelivery deadline: {flow['deadline_hours']} hours from intake."
        if flow.get("risk_score") is not None:
            task_text += f"\nImpact score: {flow['risk_score']}; environment: {flow.get('task_type') or 'personal'}."
        if not flow.get("task_id") and not flow.get("cancelled"):
            # Recover a committed creation if its response was lost. The key is
            # persisted before POST and scoped to this one intake, not its wording.
            key = flow.get("task_create_key")
            task = None
            if key:
                existing = await _task_request(request, "GET", "/api/tasks")
                if not existing.is_success or not isinstance(existing.json(), list):
                    raise HTTPException(status_code=502, detail="Could not check the previous task creation. Retry your last message.")
                task = next((t for t in existing.json() if t.get("external_source") == "sarvam_chat_intake" and t.get("external_id") == key), None)
            else:
                key = flow["task_create_key"] = str(uuid4())
                flows.save(scope, flow)
            if task is None:
                created = await _task_request(request, "POST", "/api/tasks", {
                    "title": ((flow.get("lead") or {}).get("plan") or {}).get("title") or flow["task"].splitlines()[0][:120],
                    "description": task_text, "assigned_agent_id": None,
                    "external_source": "sarvam_chat_intake", "external_id": key,
                })
                if not created.is_success:
                    raise HTTPException(status_code=502, detail="Task creation failed. Retry your last message to start implementation.")
                task = created.json()
            try:
                flow["task_id"] = str(UUID(task["id"]))
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise HTTPException(status_code=502, detail="Kalo did not return a valid task ID. No assignment was sent.") from exc
            flow["target_agent_id"] = scope.split("/agents/", 1)[1].split("/", 1)[0]
            flow.setdefault("user_id", scope.split(":", 1)[0])
            flows.save(scope, flow)
            flows.save(f"task:{flow['task_id']}", {"scope": scope, "user_id": flow["user_id"], "held": True})
        if not flow.get("task_id") or flow.get("assignment_done"):
            return
        patch = {"status": "cancelled"} if flow.get("cancelled") else {
            "assigned_agent_id": flow["target_agent_id"],
            "handoff_note": implementation_brief(task_text, answers=flow["answers"]),
        }
        if flow.get("lead") and not flow.get("cancelled"):
            patch["handoff_note"] = implementation_brief(flow["task"], public_lead(flow["lead"]))
        already_assigned = False
        if flow.get("assignment_attempted") and not flow.get("cancelled"):
            existing = await _task_request(request, "GET", "/api/tasks")
            if not existing.is_success or not isinstance(existing.json(), list):
                raise HTTPException(status_code=502, detail="Could not confirm the previous assignment. Retry your last message.")
            task = next((t for t in existing.json() if t.get("id") == flow["task_id"]), None)
            already_assigned = bool(task and task.get("assigned_agent_id") == flow["target_agent_id"])
        if not already_assigned:
            flow["assignment_attempted"] = True
            flows.save(scope, flow)
            response = await _task_request(request, "PATCH", f"/api/tasks/{flow['task_id']}", patch)
            if not response.is_success:
                raise HTTPException(status_code=502, detail="Your task is saved, but assignment failed. Send the same message again to retry.")
        flow["assignment_done"] = True
        flows.save(scope, flow)
        record = flows.get(f"task:{flow['task_id']}") or {"scope": scope, "user_id": flow["user_id"]}
        record["held"] = False
        flows.save(f"task:{flow['task_id']}", record)

    @app.post("/api/tasks")
    @app.post("/tasks")
    async def intercept_task_creation(request: Request) -> Response:
        owner = await _task_request(request, "GET", "/api/world/me")
        if owner.status_code != 200:
            return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
        user_id = owner.json().get("id")
        if not user_id:
            raise HTTPException(status_code=502, detail="Could not identify your account.")
        try:
            payload = await request.json()
            text = "\n\n".join(str(payload.get(k) or "").strip() for k in ("title", "description", "handoff_note") if payload.get(k))
            teach_req = intake_request(user_id, text, request.headers, active_ctx, payload.pop("intake", None))
        except (ValueError, TypeError, AttributeError) as exc:
            return JSONResponse(status_code=422, content={"error": str(exc)})
        agent_id = payload.get("assigned_agent_id")
        path = f"/api/world/agents/{agent_id}/messages" if agent_id else None
        scope = f"{user_id}:{path}" if path else f"{user_id}:/api/tasks"
        async with flow_locks.setdefault(scope, asyncio.Lock()):
            current = flows.get(scope)
            if agent_id and current and (current["stage"] != "released" or (current.get("task_id") and not current.get("assignment_done"))):
                return JSONResponse(status_code=409, content={"error": "Finish the active Classroom discussion or end learning before assigning another task to this agent."})
            decision = await engine.decide(teach_req)
            mode_reason = summarize_mode_reason(decision)
            teaching = bool(agent_id and decision.mode != "direct_helping")
            if teaching and payload.get("team_id"):
                return JSONResponse(status_code=422, content={"error": "Choose a single agent for a task that needs Classroom discussion."})
            if teaching:
                agent = await _task_request(request, "GET", f"/api/world/agents/{agent_id}")
                if agent.status_code != 200:
                    return Response(content=agent.content, status_code=agent.status_code, media_type="application/json")
                payload["assigned_agent_id"] = None
            else:
                payload["description"] = decision.wrapped_prompt
            created = await _task_request(request, "POST", "/api/tasks", payload)
            if not created.is_success:
                return Response(content=created.content, status_code=created.status_code, media_type="application/json")
            task = created.json()
            intake = {"mode": decision.mode, "mode_reason": mode_reason, "skill_score": decision.skill_score, "topic": teach_req.topic, "agent_id": agent_id, "classroom_id": None}
            record = {"scope": scope, "user_id": user_id, "held": teaching, "request": teach_req.model_dump(mode="json"), "decision": decision.model_dump(mode="json")}
            flows.save(f"task:{task['id']}", record)
            if teaching:
                flow = {"stage": "design_question", "task": text, "topic": teach_req.topic, "mode": decision.mode, "mode_reason": mode_reason, "answers": [], "task_id": task["id"], "target_agent_id": agent_id, "user_id": user_id, "test_run": request.headers.get("x-loka-test-run") == "true"}
                await _prepare_lead(flow, user_id)
                message = await _task_request(request, "POST", path, {"body": lead_prompt(flow) if flow.get("lead") else teaching_turn(flow)})
                if not message.is_success:
                    await _task_request(request, "PATCH", f"/api/tasks/{task['id']}", {"status": "cancelled"})
                    record["held"] = False
                    flows.save(f"task:{task['id']}", record)
                    return JSONResponse(status_code=502, content={"error": "Classroom could not be opened. The unstarted task was cancelled. Please retry."})
                flow["root_message_id"] = message.json()["id"]
                flow["sent_at"] = message.json().get("created_at", "")
                flows.save(scope, flow)
                intake["classroom_id"] = flow["root_message_id"]
            task["intake"] = intake
            return JSONResponse(status_code=created.status_code, content=task)

    @app.patch("/api/tasks/{task_id}")
    @app.patch("/tasks/{task_id}")
    async def intercept_task_edit(task_id: str, request: Request) -> Response:
        held = flows.get(f"task:{task_id}")
        if held and held.get("held"):
            owner = await _task_request(request, "GET", "/api/world/me")
            if owner.status_code != 200:
                return Response(content=owner.content, status_code=owner.status_code, media_type="application/json")
            if owner.json().get("id") != held["user_id"]:
                raise HTTPException(status_code=403)
            patch = await request.json()
            if patch.get("assigned_agent_id") or patch.get("assignee_user_id") or patch.get("status") not in (None, "todo", "cancelled"):
                return JSONResponse(status_code=409, content={"error": "This task is waiting in Classroom. Finish the discussion or end learning before starting work."})
        response = await _forward_to_rust(request, f"/api/tasks/{task_id}")
        if held and held.get("held") and response.status_code < 300 and (await request.json()).get("status") == "cancelled":
            flow = flows.get(held["scope"])
            if flow and flow.get("task_id") == task_id:
                flow.update(stage="released", cancelled=True, assignment_done=True)
                flows.save(held["scope"], flow)
            held["held"] = False
            flows.save(f"task:{task_id}", held)
        return response

    @app.post("/api/world/agents/{agent_id}/messages")
    async def intercept_agent_message_api(agent_id: str, request: Request) -> Response:
        return await _intercept_rust_message(request, f"/api/world/agents/{agent_id}/messages")

    @app.post("/world/agents/{agent_id}/messages")
    async def intercept_agent_message_bare(agent_id: str, request: Request) -> Response:
        return await _intercept_rust_message(request, f"/world/agents/{agent_id}/messages")

    @app.post("/api/world/tasks/{task_id}/room/messages")
    async def intercept_room_message_api(task_id: str, request: Request) -> Response:
        return await _intercept_rust_message(request, f"/api/world/tasks/{task_id}/room/messages")

    @app.post("/world/tasks/{task_id}/room/messages")
    async def intercept_room_message_bare(task_id: str, request: Request) -> Response:
        return await _intercept_rust_message(request, f"/world/tasks/{task_id}/room/messages")

    # =========================================================================
    # 3. TRANSPARENT REVERSE PROXY TO LOKA RUST BACKEND (Everything Else)
    # =========================================================================

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    async def proxy_all_other_rust_routes(full_path: str, request: Request) -> Response:
        return await _forward_to_rust(request, f"/{full_path}")

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run("main:app", host="127.0.0.1", port=settings.port, reload=True, timeout_graceful_shutdown=3)
