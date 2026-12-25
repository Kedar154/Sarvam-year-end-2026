"""FastAPI application for Kalo."""
from __future__ import annotations

import base64
import binascii
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from config import KALO_DIR, Settings, get_settings
from engine.store import Store
from flow import FlowError, FlowService

COOKIE_NAME = "kalo_uid"
HEX_UID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
WEB_DIR = KALO_DIR / "web"

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json",
    ".woff2": "font/woff2",
}


class CreateTaskRequest(BaseModel):
    text: str
    hours_left: float | None = None
    high_risk: bool = False


class SelectSkillRequest(BaseModel):
    skill: str


class SelfRatingRequest(BaseModel):
    level: int


class AnswerRequest(BaseModel):
    text: str = ""
    skip: bool = False
    fill_gaps: bool = False
    selected_option: str | None = None
    reason: str | None = None


class ModeRequest(BaseModel):
    mode: str | None = None
    just_do_it: bool = False
    confirm_high_risk: bool = False


class DeadlineRequest(BaseModel):
    hours_left: float | None = None


class ApproveRequest(BaseModel):
    approved: bool


class RiskRequest(BaseModel):
    high_risk: bool


class PreviewRequest(BaseModel):
    hours_left: float | None = None


class KeepSkillRequest(BaseModel):
    keep: bool


class ProfileRequest(BaseModel):
    id: str


class SpeakRequest(BaseModel):
    text: str
    language_code: str = "en-IN"


class DictationRequest(BaseModel):
    audio: str = Field(default="")
    language: str | None = None
    before: str | None = None
    after: str | None = None


def _error(message: str, code: str, status_code: int) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": message, "code": code})


def _resolve_db_path(raw: str) -> str:
    if raw == ":memory:":
        return raw
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    return str(KALO_DIR / p)


def _decode_base64_audio(raw: str) -> bytes | None:
    text = (raw or "").strip()
    if not text:
        return None
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1].strip()
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not decoded:
        return None
    return decoded


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    store = Store(_resolve_db_path(cfg.kalo_db))
    store.fail_stale_running_demo_tasks()
    flow = FlowService(store=store, settings=cfg)

    app = FastAPI(title="Kalo", version="0.1.0")
    app.state.settings = cfg
    app.state.store = store
    app.state.flow = flow

    @app.middleware("http")
    async def kalo_uid_middleware(request: Request, call_next):
        raw_uid = (request.cookies.get(COOKIE_NAME) or "").strip().lower()
        needs_cookie = not bool(HEX_UID_RE.match(raw_uid))
        uid = uuid.uuid4().hex if needs_cookie else raw_uid
        request.state.user_id = uid
        response = await call_next(request)
        if needs_cookie:
            response.set_cookie(
                key=COOKIE_NAME,
                value=uid,
                httponly=True,
                samesite="lax",
                path="/",
            )
        return response

    @app.exception_handler(FlowError)
    async def flow_error_handler(_request: Request, exc: FlowError) -> JSONResponse:
        return _error(exc.message, exc.code, exc.status_code)

    def _uid(request: Request) -> str:
        return str(request.state.user_id)

    def _usage_hook(product: str, model: str, ms: int, ok: bool, detail: str) -> None:
        store.log_usage(product, model, ms, ok, detail)

    # ------------------------------------------------------------------
    # Static frontend
    # ------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    async def index() -> Response:
        index_path = WEB_DIR / "index.html"
        if index_path.is_file():
            return FileResponse(index_path, media_type="text/html; charset=utf-8")
        return HTMLResponse(
            "<!doctype html><html><head><title>Kalo</title></head>"
            "<body><h1>Kalo API is running</h1></body></html>",
            status_code=200,
        )

    @app.get("/static/{asset_path:path}")
    async def static_asset(asset_path: str) -> Response:
        web_root = WEB_DIR.resolve()
        candidate = (web_root / asset_path).resolve()
        try:
            candidate.relative_to(web_root)
        except ValueError:
            return _error("Not found.", "not_found", 404)
        if not candidate.is_file():
            return _error("Not found.", "not_found", 404)
        media_type = MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
        return FileResponse(candidate, media_type=media_type)

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------
    @app.get("/health")
    async def health() -> dict[str, Any]:
        runner_status = "ready" if cfg.runner == "demo" else "not_connected"
        return {
            "ok": True,
            "sarvam_key_set": cfg.has_sarvam_key,
            "loka_token_set": cfg.has_loka_token,
            "runner": cfg.runner,
            "runner_status": runner_status,
            "public_mode": cfg.kalo_public,
            "mock": cfg.kalo_mock,
        }

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    @app.post("/tasks", status_code=201)
    async def create_task(body: CreateTaskRequest, request: Request) -> dict[str, Any]:
        return await flow.create_task(
            _uid(request),
            body.text,
            hours_left=body.hours_left,
            high_risk=body.high_risk,
        )

    @app.get("/tasks/{task_id}")
    async def get_task(task_id: str, request: Request) -> dict[str, Any]:
        return flow.get_task(_uid(request), task_id)

    @app.post("/tasks/{task_id}/skill")
    async def select_skill(task_id: str, body: SelectSkillRequest, request: Request) -> dict[str, Any]:
        return await flow.select_skill(_uid(request), task_id, body.skill)

    @app.post("/tasks/{task_id}/rating")
    async def set_rating(task_id: str, body: SelfRatingRequest, request: Request) -> dict[str, Any]:
        return await flow.set_self_rating(_uid(request), task_id, body.level)

    @app.post("/tasks/{task_id}/answer")
    async def submit_answer(task_id: str, body: AnswerRequest, request: Request) -> dict[str, Any]:
        return await flow.submit_answer(
            _uid(request),
            task_id,
            body.text,
            skip=body.skip,
            fill_gaps=body.fill_gaps,
            selected_option=body.selected_option,
            reason=body.reason,
        )

    @app.post("/tasks/{task_id}/mode")
    async def set_mode(task_id: str, body: ModeRequest, request: Request) -> dict[str, Any]:
        return flow.set_mode(
            _uid(request),
            task_id,
            body.mode,
            just_do_it=body.just_do_it,
            confirm_high_risk=body.confirm_high_risk,
        )

    @app.post("/tasks/{task_id}/deadline")
    async def set_deadline(task_id: str, body: DeadlineRequest, request: Request) -> dict[str, Any]:
        return flow.set_deadline(_uid(request), task_id, body.hours_left)

    @app.post("/tasks/{task_id}/approve")
    async def approve_task(task_id: str, body: ApproveRequest, request: Request) -> dict[str, Any]:
        return await flow.approve_task(_uid(request), task_id, body.approved)

    @app.post("/tasks/{task_id}/risk")
    async def set_risk(task_id: str, body: RiskRequest, request: Request) -> dict[str, Any]:
        return await flow.set_risk(_uid(request), task_id, body.high_risk)

    @app.post("/tasks/{task_id}/preview")
    async def preview_deadline(task_id: str, body: PreviewRequest, request: Request) -> dict[str, Any]:
        return flow.preview_deadline(_uid(request), task_id, body.hours_left)

    @app.post("/tasks/{task_id}/start")
    async def start_task(task_id: str, request: Request) -> dict[str, Any]:
        return await flow.start_task(_uid(request), task_id)

    # ------------------------------------------------------------------
    # Skills & Profiles
    # ------------------------------------------------------------------
    @app.get("/skills")
    async def list_skills(request: Request) -> dict[str, Any]:
        return flow.list_skills(_uid(request))

    @app.patch("/skills/{skill}")
    async def update_skill(skill: str, body: KeepSkillRequest, request: Request) -> dict[str, Any]:
        return flow.set_skill_keep(_uid(request), skill, body.keep)

    @app.post("/profile")
    async def set_profile(body: ProfileRequest, request: Request) -> dict[str, Any]:
        return flow.load_profile(_uid(request), body.id)

    # ------------------------------------------------------------------
    # Speech & Documents
    # ------------------------------------------------------------------
    @app.post("/speech/transcribe")
    async def speech_transcribe(
        file: UploadFile = File(...),
        mode: str = Form("transcribe"),
    ) -> Response:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            return _error("Audio file exceeds the 10 MB limit.", "payload_too_large", 413)
        if not data:
            return _error("Audio file is empty.", "bad_request", 400)
        selected_mode = "codemix" if mode == "codemix" else "transcribe"
        try:
            from sarvam import speech as sarvam_speech

            res = await sarvam_speech.transcribe_audio(
                data,
                file.filename or "recording.webm",
                content_type=file.content_type or "audio/webm",
                mode=selected_mode,
                settings=cfg,
                usage_hook=_usage_hook,
            )
            return JSONResponse(
                {
                    "text": res.text,
                    "language_code": res.language_code,
                    "ok": bool(res.ok),
                    "error": res.error,
                    "mock": bool(res.mock),
                }
            )
        except Exception:
            return JSONResponse(
                {
                    "text": "",
                    "language_code": None,
                    "ok": False,
                    "error": "Speech transcription is unavailable right now.",
                    "mock": cfg.kalo_mock,
                }
            )

    @app.post("/speech/speak")
    async def speech_speak(body: SpeakRequest) -> Response:
        text = (body.text or "").strip()
        if not text:
            return _error("Text cannot be empty.", "bad_request", 400)
        try:
            from sarvam import speech as sarvam_speech

            res = await sarvam_speech.speak_text(
                text[:2500],
                language_code=body.language_code or "en-IN",
                settings=cfg,
                usage_hook=_usage_hook,
            )
        except Exception:
            return _error("Speech synthesis is unavailable right now.", "speech_unavailable", 503)

        if not res.ok or not res.audio_bytes:
            return _error(
                res.error or "Speech synthesis is unavailable right now.",
                "speech_unavailable",
                503,
            )
        return Response(content=res.audio_bytes, media_type=res.content_type or "audio/mpeg")

    @app.post("/docs/parse")
    async def docs_parse(
        file: UploadFile = File(...),
        language: str = Form("en-IN"),
    ) -> Response:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            return _error("Document file exceeds the 10 MB limit.", "payload_too_large", 413)
        if not data:
            return _error("Document file is empty.", "bad_request", 400)
        try:
            from sarvam import docs as sarvam_docs

            res = await sarvam_docs.parse_document(
                data,
                file.filename or "design.png",
                content_type=file.content_type or "image/png",
                language=language or "en-IN",
                settings=cfg,
                usage_hook=_usage_hook,
            )
            return JSONResponse(
                {
                    "text": res.text,
                    "thin": bool(res.thin),
                    "ok": bool(res.ok),
                    "error": res.error,
                    "mock": bool(res.mock),
                }
            )
        except Exception:
            return JSONResponse(
                {
                    "text": "",
                    "thin": False,
                    "ok": False,
                    "error": "Document parsing is unavailable right now. Please type your design.",
                    "mock": cfg.kalo_mock,
                }
            )

    # ------------------------------------------------------------------
    # Loka dictation proxy compatibility
    # ------------------------------------------------------------------
    @app.get("/dictation")
    async def dictation_info() -> dict[str, bool]:
        return {"wispr": True}

    @app.post("/dictation/transcribe")
    async def dictation_transcribe(body: DictationRequest) -> Response:
        audio_bytes = _decode_base64_audio(body.audio)
        if audio_bytes is None:
            return _error("Invalid or missing base64 WAV audio.", "bad_request", 400)
        if len(audio_bytes) > MAX_UPLOAD_BYTES:
            return _error("Audio payload exceeds the 10 MB limit.", "payload_too_large", 413)
        try:
            from sarvam import speech as sarvam_speech

            res = await sarvam_speech.transcribe_audio(
                audio_bytes,
                "dictation.wav",
                content_type="audio/wav",
                mode="transcribe",
                settings=cfg,
                usage_hook=_usage_hook,
            )
        except Exception:
            return _error("Speech transcription is unavailable right now.", "speech_unavailable", 503)

        if not res.ok:
            return _error(res.error or "Speech transcription failed.", "speech_unavailable", 503)
        return JSONResponse({"text": res.text, "mock": bool(res.mock)})

    return app


app = create_app()
