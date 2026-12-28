"""FastAPI application for Kalo."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import base64
import binascii
import hashlib
import math
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from config import KALO_DIR, Settings, get_settings
from engine.store import Store
from flow import FlowError, FlowService

COOKIE_NAME = "kalo_uid"
HEX_UID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
PUBLIC_SPEECH_USER_LIMIT = 30
PUBLIC_SPEECH_TOTAL_LIMIT = 300
PUBLIC_DOCS_USER_LIMIT = 15
PUBLIC_DOCS_TOTAL_LIMIT = 150
PUBLIC_TRANSLATE_USER_LIMIT = 100
PUBLIC_TRANSLATE_TOTAL_LIMIT = 1000
PUBLIC_DICTATE_USER_LIMIT = 20
PUBLIC_DICTATE_TOTAL_LIMIT = 200
PUBLIC_ESTIMATE_USER_LIMIT = 10
PUBLIC_ESTIMATE_TOTAL_LIMIT = 100
PUBLIC_ANSWER_USER_LIMIT = 100
PUBLIC_ANSWER_TOTAL_LIMIT = 1500
# Clearing cookies makes a new user, so each network address also has a limit.
PUBLIC_IP_LIMIT_FACTOR = 3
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


def _validate_hours_left(value: float | None) -> float | None:
    if value is None:
        return None
    if not math.isfinite(value) or value < 0:
        raise ValueError("hours_left must be a non-negative finite number")
    return value


class CreateTaskRequest(BaseModel):
    text: str = Field(max_length=8000)
    hours_left: float | None = None
    high_risk: bool = False

    @field_validator("hours_left")
    @classmethod
    def check_hours(cls, v: float | None) -> float | None:
        return _validate_hours_left(v)


class SelectSkillRequest(BaseModel):
    skill: str


class SelfRatingRequest(BaseModel):
    level: int


class AnswerRequest(BaseModel):
    text: str = Field(default="", max_length=8000)
    skip: bool = False
    fill_gaps: bool = False
    selected_option: str | None = Field(default=None, max_length=2000)
    option_id: str | None = Field(default=None, max_length=80)
    reason: str | None = Field(default=None, max_length=2000)


class LanguageRequest(BaseModel):
    language: str


class ModeRequest(BaseModel):
    mode: str | None = None
    just_do_it: bool = False
    confirm_high_risk: bool = False


class ApproveRequest(BaseModel):
    approved: bool


class RiskRequest(BaseModel):
    high_risk: bool


class PreviewRequest(BaseModel):
    hours_left: float | None = None

    @field_validator("hours_left")
    @classmethod
    def check_hours(cls, v: float | None) -> float | None:
        return _validate_hours_left(v)


class DeadlineRequest(BaseModel):
    hours_left: float | None = None

    @field_validator("hours_left")
    @classmethod
    def check_hours(cls, v: float | None) -> float | None:
        return _validate_hours_left(v)


class KeepSkillRequest(BaseModel):
    keep: bool


class ProfileRequest(BaseModel):
    id: str
    confirm: bool = False


class PastWorkEstimateRequest(BaseModel):
    summary: str


class PastWorkEstimateItem(BaseModel):
    skill: str
    level: str


class PastWorkSaveRequest(BaseModel):
    estimates: list[PastWorkEstimateItem]


class SpeakRequest(BaseModel):
    text: str = Field(max_length=3000)
    language_code: str = "en-IN"


class DictationRequest(BaseModel):
    audio: str = Field(default="", max_length=((MAX_UPLOAD_BYTES + 2) // 3) * 4 + 256)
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


class AudioTooLargeError(ValueError):
    """The encoded recording is over the upload limit."""


def _decode_base64_audio(raw: str) -> bytes | None:
    text = (raw or "").strip()
    if not text:
        return None
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1].strip()
    if len(text) > ((MAX_UPLOAD_BYTES * 4) // 3) + 16:
        raise AudioTooLargeError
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
    store.prune_old_logs()
    store.fail_stale_running_demo_tasks()
    flow = FlowService(store=store, settings=cfg)
    store.fail_orphaned_demo_tasks(flow.boot_id)

    @asynccontextmanager
    async def lifespan(app):
        from sarvam.client import shared_http_client
        async def prune_daily():
            while True:
                await asyncio.sleep(86400)
                await asyncio.to_thread(store.prune_old_logs)
        cleanup = asyncio.create_task(prune_daily())
        async with shared_http_client() as client:
            app.state.http_client = client
            try:
                yield
            finally:
                cleanup.cancel()
                await asyncio.gather(cleanup, return_exceptions=True)
                await flow.drain_background()
        (await asyncio.to_thread(store.close))

    app = FastAPI(
        title="Kalo",
        lifespan=lifespan,
        version="0.1.0",
        docs_url=None if cfg.kalo_public else "/docs",
        redoc_url=None if cfg.kalo_public else "/redoc",
        openapi_url=None if cfg.kalo_public else "/openapi.json",
    )
    from request_limits import BodySizeLimit
    app.add_middleware(BodySizeLimit, max_bytes=15 * 1024 * 1024)
    app.state.settings = cfg
    app.state.store = store
    app.state.flow = flow

    @app.middleware("http")
    async def kalo_uid_middleware(request: Request, call_next):
        # Browsers set this header themselves. It stops other websites from posting forms and
        # uploads here with a visitor's browser, which would use up that visitor's limits.
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("sec-fetch-site") == "cross-site":
            return _error("Requests from other websites are not allowed.", "cross_site", 403)
        raw_uid = (request.cookies.get(COOKIE_NAME) or "").strip().lower()
        needs_cookie = not bool(HEX_UID_RE.match(raw_uid))
        uid = uuid.uuid4().hex if needs_cookie else raw_uid
        request.state.user_id = uid
        from sarvam.client import http_client_context
        token = http_client_context.set(getattr(app.state, "http_client", None))
        try:
            response = await call_next(request)
        finally:
            http_client_context.reset(token)
        if needs_cookie:
            forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
            is_https = request.url.scheme == "https" or forwarded_proto == "https"
            is_remote_public = cfg.kalo_public and (request.url.hostname or "") not in {"127.0.0.1", "localhost", "testserver"}
            response.set_cookie(
                key=COOKIE_NAME,
                value=uid,
                max_age=60 * 60 * 24 * 365,
                httponly=True,
                secure=(is_https or is_remote_public),
                samesite="lax",
                path="/",
            )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'",
        )
        return response

    @app.exception_handler(FlowError)
    async def flow_error_handler(_request: Request, exc: FlowError) -> JSONResponse:
        return _error(exc.message, exc.code, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return _error("Invalid request payload. Check field values and numeric ranges.", "bad_request", 422)

    def _uid(request: Request) -> str:
        return str(request.state.user_id)

    def _client_ip(request: Request) -> str:
        """Hashed network address. X-Forwarded-For counts only when KALO_PROXY_HOPS says a proxy set it."""
        address = request.client.host if request.client else "unknown"
        hops = cfg.trusted_proxy_hops
        if hops:
            parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
            if len(parts) >= hops:
                address = parts[-hops]
        return "ip:" + hashlib.sha256(address.encode("utf-8")).hexdigest()[:24]

    async def _usage_hook(product: str, model: str, ms: int, ok: bool, detail: str) -> None:
        await asyncio.to_thread(store.log_usage, product, model, ms, ok, detail)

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

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return FileResponse(WEB_DIR / "favicon.svg", media_type="image/svg+xml")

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
        if cfg.runner == "demo":
            runner_status = "ready" if cfg.has_sarvam_key or cfg.kalo_mock else "needs_api_key"
        else:
            runner_status = "ready" if cfg.has_mcp_token and bool(cfg.mcp_agent.strip()) else "not_connected"
        return {
            "ok": True,
            "sarvam_key_set": cfg.has_sarvam_key,
            "mcp_token_set": cfg.has_mcp_token,
            "runner": cfg.runner,
            "runner_status": runner_status,
            "public_mode": cfg.kalo_public,
            "mock": cfg.kalo_mock,
        }

    def _allow_translate(request: Request) -> Callable[[], Awaitable[bool]]:
        """Checked once for each real Mayura call. Cached translations use no quota."""

        async def _allow() -> bool:
            if not cfg.kalo_public:
                return True
            limits = [
                (_uid(request), PUBLIC_TRANSLATE_USER_LIMIT),
                (_client_ip(request), PUBLIC_TRANSLATE_USER_LIMIT * PUBLIC_IP_LIMIT_FACTOR),
            ]
            return await asyncio.to_thread(store.reserve_rate_limit, "translate", limits, PUBLIC_TRANSLATE_TOTAL_LIMIT) is None

        return _allow

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    @app.post("/tasks", status_code=201)
    async def create_task(body: CreateTaskRequest, request: Request) -> Any:
        uid = _uid(request)
        if not body.text.strip():
            raise FlowError("Task text cannot be empty.", "bad_request", 400)
        if cfg.kalo_public and len(body.text.strip()) > 500:
            raise FlowError("Task text must be 500 characters or fewer in public demo mode.", "bad_request", 400)
        task = await flow.create_task(
            uid,
            body.text,
            hours_left=body.hours_left,
            high_risk=body.high_risk,
            client_ip=_client_ip(request),
        )
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.get("/tasks")
    async def list_tasks(request: Request, limit: int = 20) -> dict[str, Any]:
        return {"tasks": (await asyncio.to_thread(flow.list_tasks, _uid(request), max(1, min(limit, 50))))}

    @app.post("/tasks/dictate")
    async def dictate_task_route(
        request: Request,
        file: UploadFile = File(...),
        tz: str = Form(""),
        tz_offset_minutes: int | None = Form(None, ge=-720, le=840),
    ) -> Response:
        limited = await _check_public_limit(request, "dictate", PUBLIC_DICTATE_USER_LIMIT, PUBLIC_DICTATE_TOTAL_LIMIT)
        if limited is not None:
            return limited
        from sarvam import dictate as sarvam_dictate

        # Sarvam counts 10 MB as 10,000,000 bytes for Dictate, a little less than our upload limit.
        data = await file.read(sarvam_dictate.MAX_AUDIO_BYTES + 1)
        if len(data) > sarvam_dictate.MAX_AUDIO_BYTES:
            return _error("Audio file exceeds the 10 MB limit.", "payload_too_large", 413)
        if not data:
            return _error("Audio file is empty.", "bad_request", 400)
        try:
            res = await sarvam_dictate.dictate_task(
                data,
                file.filename or "task.webm",
                content_type=file.content_type or "audio/webm",
                tz_name=tz.strip() or None,
                tz_offset_minutes=tz_offset_minutes,
                settings=cfg,
                usage_hook=_usage_hook,
            )
            notice: str | None = None
            if res.no_speech:
                notice = "No speech detected in the recording. Please try again or type your task."
            elif res.degraded:
                notice = "Used raw transcript because structured extraction was unavailable. Please pick a deadline."
            elif res.ok and res.deadline_unclear:
                notice = "Deadline was unclear or missing. Please pick a deadline below."
            return JSONResponse(
                {
                    "ok": bool(res.ok),
                    "task_text": res.task_text,
                    "transcript": res.transcript,
                    "deadline_phrase": res.deadline_phrase,
                    "hours_left": res.hours_left,
                    "deadline_unclear": bool(res.deadline_unclear),
                    "degraded": bool(res.degraded),
                    "no_speech": bool(res.no_speech),
                    "language_code": res.language_code,
                    "notice": notice,
                    "error": res.error,
                    "mock": bool(res.mock),
                }
            )
        except Exception:
            return JSONResponse(
                {
                    "ok": False,
                    "task_text": "",
                    "transcript": "",
                    "deadline_phrase": None,
                    "hours_left": None,
                    "deadline_unclear": True,
                    "degraded": False,
                    "no_speech": False,
                    "language_code": None,
                    "notice": None,
                    "error": "Dictation is unavailable right now. Please type your task.",
                    "mock": cfg.kalo_mock,
                }
            )

    @app.get("/tasks/{task_id}")
    async def get_task(task_id: str, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.poll_task(uid, task_id)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/skill")
    async def select_skill(task_id: str, body: SelectSkillRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.select_skill(uid, task_id, body.skill)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/rating")
    async def set_rating(task_id: str, body: SelfRatingRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.set_self_rating(uid, task_id, body.level)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/answer")
    async def submit_answer(task_id: str, body: AnswerRequest, request: Request) -> Any:
        limited = await _check_public_limit(request, "answer", PUBLIC_ANSWER_USER_LIMIT, PUBLIC_ANSWER_TOTAL_LIMIT)
        if limited is not None:
            return limited
        uid = _uid(request)
        task = await flow.submit_answer(
            uid,
            task_id,
            body.text,
            skip=body.skip,
            fill_gaps=body.fill_gaps,
            selected_option=body.selected_option,
            option_id=body.option_id,
            reason=body.reason,
        )
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/mode")
    async def set_mode(task_id: str, body: ModeRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = (await asyncio.to_thread(flow.set_mode,
            uid,
            task_id,
            body.mode,
            just_do_it=body.just_do_it,
            confirm_high_risk=body.confirm_high_risk,
        ))
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/deadline")
    async def set_deadline(task_id: str, body: DeadlineRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = (await asyncio.to_thread(flow.set_deadline, uid, task_id, body.hours_left))
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.cancel_task(uid, task_id)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/approve")
    async def approve_task(task_id: str, body: ApproveRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.approve_task(uid, task_id, body.approved)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/risk")
    async def set_risk(task_id: str, body: RiskRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.set_risk(uid, task_id, body.high_risk)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/preview")
    async def preview_deadline(task_id: str, body: PreviewRequest, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        preview = (await asyncio.to_thread(flow.preview_deadline, uid, task_id, body.hours_left))
        return await flow.localize_preview(uid, preview, allow_translate=_allow_translate(request))

    @app.post("/tasks/{task_id}/start")
    async def start_task(task_id: str, request: Request) -> dict[str, Any]:
        uid = _uid(request)
        task = await flow.start_task(uid, task_id)
        return await flow.localize_task(uid, task, allow_translate=_allow_translate(request))

    # ------------------------------------------------------------------
    # Language preference (Mayura)
    # ------------------------------------------------------------------
    @app.get("/language")
    async def get_language(request: Request) -> dict[str, Any]:
        from sarvam.translate import SUPPORTED_LANGUAGES

        lang = (await asyncio.to_thread(flow.get_user_language, _uid(request)))
        return {
            "language": lang,
            "label": SUPPORTED_LANGUAGES.get(lang, "English"),
            "languages": [{"code": k, "label": v} for k, v in SUPPORTED_LANGUAGES.items()],
        }

    @app.post("/language")
    async def set_language(body: LanguageRequest, request: Request) -> dict[str, Any]:
        return (await asyncio.to_thread(flow.set_user_language, _uid(request), body.language))

    # ------------------------------------------------------------------
    # Skills & Profiles
    # ------------------------------------------------------------------
    @app.get("/skills")
    async def list_skills(request: Request) -> dict[str, Any]:
        return (await asyncio.to_thread(flow.list_skills, _uid(request)))

    @app.patch("/skills/{skill}")
    async def update_skill(skill: str, body: KeepSkillRequest, request: Request) -> dict[str, Any]:
        return (await asyncio.to_thread(flow.set_skill_keep, _uid(request), skill, body.keep))

    @app.post("/profile")
    async def set_profile(body: ProfileRequest, request: Request) -> dict[str, Any]:
        return (await asyncio.to_thread(flow.load_profile, _uid(request), body.id, confirm=body.confirm))

    @app.post("/profile/past-work/estimate")
    async def estimate_past_work_route(body: PastWorkEstimateRequest, request: Request) -> Any:
        limited = await _check_public_limit(request, "estimate", PUBLIC_ESTIMATE_USER_LIMIT, PUBLIC_ESTIMATE_TOTAL_LIMIT)
        if limited is not None:
            return limited
        return await flow.estimate_past_work(_uid(request), body.summary)

    @app.post("/profile/past-work/save")
    async def save_past_work_route(body: PastWorkSaveRequest, request: Request) -> dict[str, Any]:
        return (await asyncio.to_thread(flow.save_past_work,
            _uid(request),
            [{"skill": item.skill, "level": item.level} for item in body.estimates],
        ))

    async def _check_public_limit(request: Request, bucket: str, user_limit: int, total_limit: int) -> JSONResponse | None:
        if not cfg.kalo_public:
            return None
        limits = [
            (_uid(request), user_limit),
            (_client_ip(request), user_limit * PUBLIC_IP_LIMIT_FACTOR),
        ]
        blocked = await asyncio.to_thread(store.reserve_rate_limit, bucket, limits, total_limit)
        if blocked is None:
            return None
        if blocked == "total":
            return _error(f"Overall daily demo limit reached for {bucket}.", "rate_limited", 429)
        return _error(f"Daily demo limit reached for {bucket}.", "rate_limited", 429)

    # ------------------------------------------------------------------
    # Speech & Documents
    # ------------------------------------------------------------------
    @app.post("/speech/transcribe")
    async def speech_transcribe(
        request: Request,
        file: UploadFile = File(...),
        mode: str = Form("transcribe"),
    ) -> Response:
        limited = await _check_public_limit(request, "speech", PUBLIC_SPEECH_USER_LIMIT, PUBLIC_SPEECH_TOTAL_LIMIT)
        if limited is not None:
            return limited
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
    async def speech_speak(body: SpeakRequest, request: Request) -> Response:
        limited = await _check_public_limit(request, "speech", PUBLIC_SPEECH_USER_LIMIT, PUBLIC_SPEECH_TOTAL_LIMIT)
        if limited is not None:
            return limited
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
        request: Request,
        file: UploadFile = File(...),
        language: str = Form("en-IN"),
    ) -> Response:
        limited = await _check_public_limit(request, "docs", PUBLIC_DOCS_USER_LIMIT, PUBLIC_DOCS_TOTAL_LIMIT)
        if limited is not None:
            return limited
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
    # Dictation proxy compatibility endpoint
    # ------------------------------------------------------------------
    _DICTATION_LANG_MAP = {
        "en": "en-IN",
        "hi": "hi-IN",
        "bn": "bn-IN",
        "gu": "gu-IN",
        "kn": "kn-IN",
        "ml": "ml-IN",
        "mr": "mr-IN",
        "od": "od-IN",
        "or": "od-IN",
        "pa": "pa-IN",
        "ta": "ta-IN",
        "te": "te-IN",
    }

    def _normalize_dictation_lang(raw: str | None) -> str | None:
        val = (raw or "").strip()
        if not val:
            return None
        low = val.lower()
        if low in _DICTATION_LANG_MAP:
            return _DICTATION_LANG_MAP[low]
        if re.match(r"^[a-z]{2}-[A-Z]{2}$", val):
            return val
        return None

    @app.get("/dictation")
    async def dictation_info() -> dict[str, bool]:
        return {"wispr": bool(cfg.has_sarvam_key or cfg.kalo_mock)}

    @app.post("/dictation/transcribe")
    async def dictation_transcribe(body: DictationRequest, request: Request) -> Response:
        limited = await _check_public_limit(request, "speech", PUBLIC_SPEECH_USER_LIMIT, PUBLIC_SPEECH_TOTAL_LIMIT)
        if limited is not None:
            return limited
        if not (cfg.has_sarvam_key or cfg.kalo_mock):
            return JSONResponse(
                status_code=412,
                content={"error": "Add SARVAM_API_KEY in kalo/.env to dictate with Sarvam Saaras"},
            )
        try:
            audio_bytes = _decode_base64_audio(body.audio)
        except AudioTooLargeError:
            return JSONResponse(status_code=413, content={"error": "That recording was too long"})
        if audio_bytes is None:
            return JSONResponse(status_code=400, content={"error": "The recording could not be read"})
        if len(audio_bytes) > MAX_UPLOAD_BYTES:
            return JSONResponse(status_code=413, content={"error": "That recording was too long"})
        lang_code = _normalize_dictation_lang(body.language)
        try:
            from sarvam import speech as sarvam_speech

            res = await sarvam_speech.transcribe_audio(
                audio_bytes,
                "dictation.wav",
                content_type="audio/wav",
                mode="transcribe",
                language_code=lang_code,
                settings=cfg,
                usage_hook=_usage_hook,
            )
        except Exception:
            return JSONResponse(status_code=502, content={"error": "Could not reach Sarvam Saaras"})

        if not res.ok:
            return JSONResponse(status_code=502, content={"error": "Could not reach Sarvam Saaras"})
        return JSONResponse({"text": res.text})

    return app


app = create_app()
