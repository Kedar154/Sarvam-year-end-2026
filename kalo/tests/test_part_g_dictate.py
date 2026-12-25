"""Tests for Sarvam Dictate v2 task extraction and deadline parsing (Part G)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from config import Settings
from sarvam.dictate import (
    DICTATE_MODEL,
    DICTATE_PATH,
    MAX_AUDIO_BYTES,
    OUTPUT_RULES,
    dictate_task,
    parse_deadline_phrase,
)

IST = timezone(timedelta(hours=5, minutes=30))


def _live_settings() -> Settings:
    return Settings(
        sarvam_api_key="test-secret-key",
        sarvam_base_url="https://api.sarvam.ai",
        kalo_mock=False,
    )


def _mock_settings() -> Settings:
    return Settings(
        sarvam_api_key="",
        sarvam_base_url="https://api.sarvam.ai",
        kalo_mock=True,
    )


def test_tomorrow_evening_near_midnight_ist_and_utc() -> None:
    before_midnight_ist = datetime(2026, 12, 25, 23, 45, tzinfo=IST)
    after_midnight_ist = datetime(2026, 12, 26, 0, 15, tzinfo=IST)

    assert parse_deadline_phrase("tomorrow evening", "Asia/Kolkata", now=before_midnight_ist) == 18.25
    assert parse_deadline_phrase("tomorrow evening", "Asia/Kolkata", now=after_midnight_ist) == 41.75

    # UTC equivalent should also resolve in Asia/Kolkata calendar date.
    assert (
        parse_deadline_phrase(
            "tomorrow evening",
            "Asia/Kolkata",
            now=before_midnight_ist.astimezone(timezone.utc),
        )
        == 18.25
    )
    assert (
        parse_deadline_phrase(
            "tomorrow evening",
            "Asia/Kolkata",
            now=after_midnight_ist.astimezone(timezone.utc),
        )
        == 41.75
    )

    before_midnight_utc = datetime(2026, 12, 25, 23, 45, tzinfo=timezone.utc)
    after_midnight_utc = datetime(2026, 12, 26, 0, 15, tzinfo=timezone.utc)
    assert parse_deadline_phrase("tomorrow evening", "UTC", now=before_midnight_utc) == 18.25
    assert parse_deadline_phrase("tomorrow evening", "UTC", now=after_midnight_utc) == 41.75

    # Offset minutes fallback (IST is +330, opposite sign of JS getTimezoneOffset).
    assert (
        parse_deadline_phrase(
            "tomorrow evening",
            "Unknown/Zone",
            tz_offset_minutes=330,
            now=before_midnight_ist,
        )
        == 18.25
    )


def test_hindi_and_hinglish_deadlines() -> None:
    now_ist = datetime(2026, 12, 25, 16, 0, tzinfo=IST)

    assert parse_deadline_phrase("कल शाम", "Asia/Kolkata", now=now_ist) == 26.0
    assert parse_deadline_phrase("2 घंटे में", "Asia/Kolkata", now=now_ist) == 2.0
    assert parse_deadline_phrase("अगले हफ्ते", "Asia/Kolkata", now=now_ist) == 144.0
    assert parse_deadline_phrase("आज रात", "Asia/Kolkata", now=now_ist) == 6.0

    assert parse_deadline_phrase("kal shaam", "Asia/Kolkata", now=now_ist) == 26.0
    assert parse_deadline_phrase("3 din mein", "Asia/Kolkata", now=now_ist) == 72.0
    assert parse_deadline_phrase("abhi", "Asia/Kolkata", now=now_ist) == 1.0
    assert parse_deadline_phrase("ek hafte mein", "Asia/Kolkata", now=now_ist) == 168.0


def test_unclear_and_missing_deadlines_return_none() -> None:
    now_ist = datetime(2026, 12, 25, 12, 0, tzinfo=IST)
    for phrase in (None, "", "   ", "null", "soon", "whenever", "later", "no rush", "jab time mile", "baad mein", "kuch din"):
        assert parse_deadline_phrase(phrase, "Asia/Kolkata", now=now_ist) is None


def test_additional_english_deadline_shapes() -> None:
    now_utc = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)  # Friday 12:00 UTC

    assert parse_deadline_phrase("asap", "UTC", now=now_utc) == 1.0
    assert parse_deadline_phrase("in 30 minutes", "UTC", now=now_utc) == 0.5
    assert parse_deadline_phrase("10 min", "UTC", now=now_utc) == 0.25
    assert parse_deadline_phrase("in 2 hours", "UTC", now=now_utc) == 2.0
    assert parse_deadline_phrase("in 3 days", "UTC", now=now_utc) == 72.0
    assert parse_deadline_phrase("2 weeks", "UTC", now=now_utc) == 336.0
    assert parse_deadline_phrase("this week", "UTC", now=now_utc) == 72.0
    assert parse_deadline_phrase("next week", "UTC", now=now_utc) == 144.0
    assert parse_deadline_phrase("eod", "UTC", now=now_utc) == 6.0
    assert parse_deadline_phrase("today evening", "UTC", now=datetime(2026, 12, 25, 19, 0, tzinfo=timezone.utc)) == 1.0
    assert parse_deadline_phrase("tonight", "UTC", now=datetime(2026, 12, 25, 23, 0, tzinfo=timezone.utc)) == 1.0
    assert parse_deadline_phrase("tomorrow morning", "UTC", now=now_utc) == 21.0
    assert parse_deadline_phrase("tomorrow afternoon", "UTC", now=now_utc) == 26.0
    assert parse_deadline_phrase("tomorrow night", "UTC", now=now_utc) == 33.0
    assert parse_deadline_phrase("monday", "UTC", now=now_utc) == 78.0


@pytest.mark.asyncio
async def test_no_speech_returns_ok_with_no_speech_flag() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"transcript": "", "text": "   ", "language_code": "hi-IN"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await dictate_task(
            b"fake-audio",
            "clip.webm",
            settings=_live_settings(),
            client=client,
        )

    assert res.ok is True
    assert res.no_speech is True
    assert res.task_text == ""
    assert res.transcript == ""
    assert res.language_code == "hi-IN"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {
            "transcript": "Add Redis caching to products endpoint",
            "degraded": "llm_timeout",
            "output": {"text": '{"task": "Add Redis caching", "deadline_phrase": "tomorrow"}'},
            "language_code": "en-IN",
        },
        {
            "transcript": "Add Redis caching to products endpoint",
            "output": {
                "degraded": "llm_error",
                "text": '{"task": "Add Redis caching", "deadline_phrase": "tomorrow"}',
            },
            "language_code": "en-IN",
        },
    ],
)
async def test_degraded_falls_back_to_raw_transcript(payload: dict[str, object]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await dictate_task(
            b"fake-audio",
            "clip.webm",
            settings=_live_settings(),
            client=client,
        )

    assert res.ok is True
    assert res.degraded is True
    assert res.task_text == "Add Redis caching to products endpoint"
    assert res.transcript == "Add Redis caching to products endpoint"
    assert res.deadline_phrase is None
    assert res.hours_left is None
    assert res.deadline_unclear is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_output_text",
    [
        "not valid json at all",
        '{"deadline_phrase": "tomorrow"}',
        '{"task": "   ", "deadline_phrase": "tomorrow"}',
        '["task", "deadline"]',
    ],
)
async def test_invalid_output_json_falls_back_to_raw_transcript(bad_output_text: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "transcript": "Fix the pagination bug",
                "output": {"text": bad_output_text},
                "language_code": "en-IN",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await dictate_task(
            b"fake-audio",
            "clip.webm",
            settings=_live_settings(),
            client=client,
        )

    assert res.ok is True
    assert res.degraded is True
    assert res.task_text == "Fix the pagination bug"
    assert res.transcript == "Fix the pagination bug"
    assert res.deadline_unclear is True
    assert res.deadline_phrase is None
    assert res.hours_left is None


@pytest.mark.asyncio
async def test_api_timeout_fails_soft_without_raising() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await dictate_task(
            b"fake-audio",
            "clip.webm",
            settings=_live_settings(),
            client=client,
        )

    assert res.ok is False
    assert res.task_text == ""
    assert res.transcript == ""
    assert res.error == "timeout"


@pytest.mark.asyncio
async def test_multipart_hits_exact_path_and_omits_empty_fields() -> None:
    captured: dict[str, object] = {}
    usage_events: list[tuple[str, str, int, bool, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = request.read()
        captured["content_type"] = request.headers.get("content-type", "")
        captured["auth"] = request.headers.get("api-subscription-key")
        return httpx.Response(
            200,
            json={
                "transcript": "Add cache by tomorrow evening",
                "output": {
                    "text": '```json\n{"task": "Add cache", "deadline_phrase": "tomorrow evening"}\n```'
                },
                "language_code": "en-IN",
            },
        )

    now_ist = datetime(2026, 12, 25, 23, 45, tzinfo=IST)
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await dictate_task(
            b"fake-audio-bytes",
            "voice.webm",
            tz_name="Asia/Kolkata",
            now=now_ist,
            settings=_live_settings(),
            client=client,
            usage_hook=lambda product, model, ms, ok, detail: usage_events.append(
                (product, model, ms, ok, detail)
            ),
        )

    assert captured["path"] == DICTATE_PATH == "/v2/dictate"
    assert not str(captured["path"]).endswith("/")
    assert captured["auth"] == "test-secret-key"

    body_text = bytes(captured["body"]).decode("utf-8", errors="replace")
    assert 'name="language_code"' in body_text
    assert "auto" in body_text
    assert 'name="output_rules"' in body_text
    assert OUTPUT_RULES in body_text
    assert 'name="file"; filename="voice.webm"' in body_text
    # Ensure no empty optional form fields were sent.
    assert 'name="keyterms"' not in body_text
    assert 'name="prompt"' not in body_text
    assert 'name="context"' not in body_text

    assert res.ok is True
    assert res.task_text == "Add cache"
    assert res.deadline_phrase == "tomorrow evening"
    assert res.hours_left == 18.25
    assert res.deadline_unclear is False
    assert res.degraded is False
    assert res.mock is False

    assert len(usage_events) == 1
    assert usage_events[0][0] == "dictate"
    assert usage_events[0][1] == DICTATE_MODEL
    assert usage_events[0][3] is True


@pytest.mark.asyncio
async def test_mock_mode_and_size_guards() -> None:
    now_ist = datetime(2026, 12, 25, 23, 45, tzinfo=IST)
    mock_res = await dictate_task(
        b"fake-audio",
        "clip.webm",
        tz_name="Asia/Kolkata",
        now=now_ist,
        settings=_mock_settings(),
    )
    assert mock_res.ok is True
    assert mock_res.mock is True
    assert mock_res.task_text.startswith("[MOCK]")
    assert mock_res.deadline_phrase == "tomorrow evening"
    assert mock_res.hours_left == 18.25
    assert mock_res.deadline_unclear is False

    empty_res = await dictate_task(b"", "clip.webm", settings=_mock_settings())
    assert empty_res.ok is False
    assert empty_res.error == "empty_audio"

    big_res = await dictate_task(
        b"x" * (MAX_AUDIO_BYTES + 1),
        "big.webm",
        settings=_mock_settings(),
    )
    assert big_res.ok is False
    assert big_res.error == "audio_too_large"


@pytest.mark.asyncio
async def test_string_null_deadline_treated_as_unclear() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "transcript": "Clean up the config parser",
                "output": {"text": '{"task": "Clean up the config parser", "deadline_phrase": "null"}'},
                "language_code": "en-IN",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await dictate_task(
            b"fake-audio",
            "clip.webm",
            settings=_live_settings(),
            client=client,
        )

    assert res.ok is True
    assert res.task_text == "Clean up the config parser"
    assert res.deadline_phrase is None
    assert res.hours_left is None
    assert res.deadline_unclear is True


def test_part_g_api_tasks_dictate_never_creates_task_and_handles_limits(tmp_path) -> None:
    from unittest.mock import AsyncMock, patch
    from fastapi.testclient import TestClient
    import app as app_module
    from config import Settings
    from sarvam.dictate import DictateTaskResult

    cfg = Settings(
        sarvam_api_key="",
        runner="demo",
        kalo_db=str(tmp_path / "dictate_api.db"),
        kalo_mock=True,
        kalo_public=False,
    )
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        # Mock mode returns structured task + deadline and creates ZERO tasks in SQLite
        resp = client.post(
            "/tasks/dictate",
            files={"file": ("task.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 64, "audio/webm")},
            data={"tz": "Asia/Kolkata", "tz_offset_minutes": "330"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["mock"] is True
        assert body["task_text"]
        assert body["hours_left"] is not None
        uid = client.cookies.get("kalo_uid")
        assert app.state.store.list_tasks(uid) == []

        # No speech -> clear notice, ok=True
        with patch(
            "sarvam.dictate.dictate_task",
            new=AsyncMock(
                return_value=DictateTaskResult(
                    ok=True, task_text="", transcript="", no_speech=True, deadline_unclear=True
                )
            ),
        ):
            r_ns = client.post(
                "/tasks/dictate",
                files={"file": ("silence.webm", b"fake", "audio/webm")},
            )
        assert r_ns.status_code == 200
        assert r_ns.json()["no_speech"] is True
        assert r_ns.json()["task_text"] == ""
        assert r_ns.json()["notice"]

        # Degraded -> raw transcript returned, deadline empty & notice asks user
        with patch(
            "sarvam.dictate.dictate_task",
            new=AsyncMock(
                return_value=DictateTaskResult(
                    ok=True,
                    task_text="fix the login bug tomorrow",
                    transcript="fix the login bug tomorrow",
                    deadline_phrase=None,
                    hours_left=None,
                    deadline_unclear=True,
                    degraded=True,
                )
            ),
        ):
            r_deg = client.post(
                "/tasks/dictate",
                files={"file": ("deg.webm", b"fake", "audio/webm")},
            )
        assert r_deg.status_code == 200
        assert r_deg.json()["degraded"] is True
        assert r_deg.json()["hours_left"] is None
        assert r_deg.json()["task_text"] == "fix the login bug tomorrow"

        # Empty upload rejected cleanly
        r_empty = client.post(
            "/tasks/dictate",
            files={"file": ("empty.webm", b"", "audio/webm")},
        )
        assert r_empty.status_code == 400


def test_part_g_api_tasks_dictate_public_rate_limit(tmp_path) -> None:
    from fastapi.testclient import TestClient
    import app as app_module
    from config import Settings

    cfg = Settings(
        sarvam_api_key="",
        runner="demo",
        kalo_db=str(tmp_path / "dictate_pub.db"),
        kalo_mock=True,
        kalo_public=True,
    )
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        for _ in range(app_module.PUBLIC_DICTATE_USER_LIMIT):
            r = client.post(
                "/tasks/dictate",
                files={"file": ("task.webm", b"fake", "audio/webm")},
            )
            assert r.status_code == 200
        over = client.post(
            "/tasks/dictate",
            files={"file": ("task.webm", b"fake", "audio/webm")},
        )
        assert over.status_code == 429


def test_parse_deadline_phrase_explicit_times_and_half_hour() -> None:
    # Friday 2026-12-25 14:00 IST -> 08:30 UTC
    now = datetime(2026, 12, 25, 8, 30, tzinfo=timezone.utc)
    # "half an hour" must be 0.5 (not 1.0)
    assert parse_deadline_phrase("half an hour", "Asia/Kolkata", now=now) == 0.5
    assert parse_deadline_phrase("in half an hour", "Asia/Kolkata", now=now) == 0.5
    assert parse_deadline_phrase("half hour", "Asia/Kolkata", now=now) == 0.5

    # "monday 9am" -> Monday 2026-12-28 09:00 IST (67.0 hours from Fri 14:00 IST, NOT 18:00 = 76.0)
    assert parse_deadline_phrase("monday 9am", "Asia/Kolkata", now=now) == 67.0
    # "5:30 pm" -> today 17:30 IST (3.5 hours)
    assert parse_deadline_phrase("5:30 pm", "Asia/Kolkata", now=now) == 3.5
    # "17:00" -> today 17:00 IST (3.0 hours)
    assert parse_deadline_phrase("17:00", "Asia/Kolkata", now=now) == 3.0
    # "subah 9 baje" -> today 09:00 already passed, so tomorrow 09:00 IST (19.0 hours)
    assert parse_deadline_phrase("subah 9 baje", "Asia/Kolkata", now=now) == 19.0
    # "kal subah 9 baje" -> tomorrow 09:00 IST (19.0 hours)
    assert parse_deadline_phrase("kal subah 9 baje", "Asia/Kolkata", now=now) == 19.0
    # "tomorrow 5:30 pm" -> tomorrow 17:30 IST (27.5 hours)
    assert parse_deadline_phrase("tomorrow 5:30 pm", "Asia/Kolkata", now=now) == 27.5
    # "shaam 6 baje" -> today 18:00 IST (4.0 hours)
    assert parse_deadline_phrase("shaam 6 baje", "Asia/Kolkata", now=now) == 4.0

    # Present time hint that cannot be parsed -> MUST return None
    for bad in [
        "monday 25:00",
        "tomorrow 13pm",
        "9:75 am",
        "subah 25 baje",
        "monday at 30:00",
        "at invalid:time",
        "at soonish",
    ]:
        assert parse_deadline_phrase(bad, "Asia/Kolkata", now=now) is None, f"Expected None for {bad!r}"
