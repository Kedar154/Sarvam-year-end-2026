"""Sarvam Dictate v2 wrapper for voice-to-task extraction and deadline parsing."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from config import Settings, get_settings
from sarvam.client import UsageHook, is_mock, post_multipart

DICTATE_PATH = "/v2/dictate"
DICTATE_MODEL = "dictate-v2"
MAX_AUDIO_BYTES = 10_000_000
DICTATE_TIMEOUT = 25.0

OUTPUT_RULES = (
    'Return JSON: {"task": string | null (the coding task to do), '
    '"deadline_phrase": string | null (exact deadline or time phrase spoken by the user, '
    'or null if none was mentioned)}. Write null when it was not said.'
)

_DEFAULT_TZ = timezone(timedelta(hours=5, minutes=30))

_FALLBACK_TZ_OFFSETS: dict[str, int] = {
    "utc": 0,
    "etc/utc": 0,
    "gmt": 0,
    "etc/gmt": 0,
    "asia/kolkata": 330,
    "asia/calcutta": 330,
    "asia/dubai": 240,
    "asia/singapore": 480,
    "asia/hong_kong": 480,
    "asia/shanghai": 480,
    "asia/tokyo": 540,
    "asia/seoul": 540,
    "europe/london": 0,
    "europe/dublin": 0,
    "europe/lisbon": 0,
    "europe/berlin": 60,
    "europe/paris": 60,
    "europe/amsterdam": 60,
    "europe/zurich": 60,
    "america/new_york": -300,
    "america/toronto": -300,
    "america/chicago": -360,
    "america/denver": -420,
    "america/los_angeles": -480,
    "australia/sydney": 600,
}

_NUMBER_WORDS: dict[str, float] = {
    "a": 1.0,
    "an": 1.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "half": 0.5,
    "ek": 1.0,
    "do": 2.0,
    "teen": 3.0,
    "char": 4.0,
    "paanch": 5.0,
    "panch": 5.0,
    "chhe": 6.0,
    "saat": 7.0,
    "aath": 8.0,
    "aadha": 0.5,
    "adha": 0.5,
    "एक": 1.0,
    "दो": 2.0,
    "तीन": 3.0,
    "चार": 4.0,
    "पांच": 5.0,
    "पाँच": 5.0,
    "छह": 6.0,
    "सात": 7.0,
    "आठ": 8.0,
    "आधा": 0.5,
}

_WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_UNCLEAR_EXACT = {
    "null",
    "none",
    "n/a",
    "soon",
    "whenever",
    "later",
    "no rush",
    "not urgent",
    "eventually",
    "someday",
    "anytime",
    "jab time mile",
    "baad mein",
    "baad me",
    "kuch din",
    "kuch din mein",
    "jab bhi",
    "jaldi",
}

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
_WS_RE = re.compile(r"\s+")

_HALF_UNIT_RE = re.compile(
    r"\b(?:half\s+(?:an?\s+)?|aadha\s+|adha\s+)(?P<unit>hours?|hrs?|ghanta|ghante|days?|din|weeks?|hafte|hafta)\b"
)
_HI_HALF_UNIT_RE = re.compile(r"आधा\s*(?P<unit>घंटा|घंटे|दिन|हफ्ता|हफ्ते)")

_BAJE_TIME_RE = re.compile(
    r"(?:(?P<period>subah|dopahar|shaam|sham|raat|सुबह|दोपहर|शाम|रात)\s+)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{1,2}))?\s*(?:baje|बजे)"
)
_AMPM_TIME_RE = re.compile(
    r"\b(?P<hour>\d{1,2})(?::(?P<minute>\d{1,2}))?\s*(?P<meridiem>a\.?m\.?|p\.?m\.?)\b"
)
_H24_TIME_RE = re.compile(r"\b(?P<hour>\d{1,2}):(?P<minute>\d{1,2})\b")
_TIME_HINT_RE = re.compile(
    r"(?:\d+\s*:\s*\d+|\b\d+\s*(?:a\.?m\.?|p\.?m\.?|baje|o'?clock)\b|\d+\s*बजे|\bat\s+\S+)"
)

_ASCII_NUM_UNIT_RE = re.compile(
    r"\b(?P<num>\d+(?:\.\d+)?|a|an|half|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"ek|do|teen|char|paanch|panch|chhe|saat|aath|aadha|adha)\s+"
    r"(?P<unit>minutes?|mins?|hours?|hrs?|ghante|ghanta|days?|din|weeks?|hafte|hafta|hafton)\b"
)
_HI_NUM_UNIT_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?|एक|दो|तीन|चार|पांच|पाँच|छह|सात|आठ|आधा)\s*"
    r"(?P<unit>मिनट|घंटे|घंटा|दिन|हफ्ते|हफ्ता|हफ्तों)"
)

_WEEKDAY_RE = re.compile(
    r"\b(?:next\s+|this\s+|on\s+|by\s+)?"
    r"(?P<day>monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|"
    r"friday|fri|saturday|sat|sunday|sun)\b"
)


@dataclass(frozen=True)
class DictateTaskResult:
    ok: bool
    task_text: str
    transcript: str
    deadline_phrase: str | None = None
    hours_left: float | None = None
    deadline_unclear: bool = False
    degraded: bool = False
    no_speech: bool = False
    language_code: str | None = None
    error: str | None = None
    mock: bool = False


def _resolve_tz(tz_name: str | None, tz_offset_minutes: int | None) -> tzinfo:
    """Resolve a user timezone with safe Windows fallbacks.

    `tz_offset_minutes` uses standard UTC offset minutes where IST is +330 and
    UTC-5 is -300. This is the opposite sign of JS `Date.getTimezoneOffset()`.
    """
    cleaned = (tz_name or "").strip()
    if cleaned:
        try:
            return ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            pass

        offset = _FALLBACK_TZ_OFFSETS.get(cleaned.lower())
        if offset is not None:
            return timezone(timedelta(minutes=offset))

    if tz_offset_minutes is not None:
        offset_int = int(tz_offset_minutes)
        if -1439 <= offset_int <= 1439:
            return timezone(timedelta(minutes=offset_int))

    return _DEFAULT_TZ


def _normalize_phrase(phrase: str) -> str:
    return _WS_RE.sub(" ", phrase.strip().lower())


def _parse_number(token: str) -> float | None:
    if token in _NUMBER_WORDS:
        return _NUMBER_WORDS[token]
    try:
        value = float(token)
    except ValueError:
        return None
    return value if value > 0 else None


def _hours_until(target: datetime, local_now: datetime, *, past_fallback: float = 1.0) -> float:
    delta_hours = (target - local_now).total_seconds() / 3600.0
    if delta_hours <= 0:
        return past_fallback
    return round(delta_hours, 2)


def _extract_explicit_time(text: str) -> tuple[bool, tuple[int, int] | None]:
    """Return (has_time_hint, (hour24, minute) or None if unparseable/invalid)."""
    has_hint = bool(_TIME_HINT_RE.search(text))

    baje = _BAJE_TIME_RE.search(text)
    if baje:
        hour = int(baje.group("hour"))
        minute = int(baje.group("minute")) if baje.group("minute") is not None else 0
        period = (baje.group("period") or "").strip()
        if minute < 0 or minute > 59:
            return True, None
        if period in {"subah", "सुबह"}:
            if not (1 <= hour <= 12):
                return True, None
            hour24 = 0 if hour == 12 else hour
        elif period in {"dopahar", "दोपहर"}:
            if not (1 <= hour <= 12):
                return True, None
            hour24 = hour + 12 if 1 <= hour <= 6 else hour
        elif period in {"shaam", "sham", "शाम"}:
            if not (1 <= hour <= 12):
                return True, None
            hour24 = 12 if hour == 12 else hour + 12
        elif period in {"raat", "रात"}:
            if not (1 <= hour <= 12):
                return True, None
            if hour == 12:
                hour24 = 0
            elif 1 <= hour <= 4:
                hour24 = hour
            else:
                hour24 = hour + 12
        else:
            if not (0 <= hour <= 23):
                return True, None
            hour24 = hour
        return True, (hour24, minute)

    ampm = _AMPM_TIME_RE.search(text)
    if ampm:
        hour = int(ampm.group("hour"))
        minute = int(ampm.group("minute")) if ampm.group("minute") is not None else 0
        mer = ampm.group("meridiem").replace(".", "")
        if not (1 <= hour <= 12) or not (0 <= minute <= 59):
            return True, None
        if mer == "am":
            hour24 = 0 if hour == 12 else hour
        else:
            hour24 = 12 if hour == 12 else hour + 12
        return True, (hour24, minute)

    h24 = _H24_TIME_RE.search(text)
    if h24:
        hour = int(h24.group("hour"))
        minute = int(h24.group("minute"))
        if not (0 <= hour <= 23) or not (0 <= minute <= 59):
            return True, None
        return True, (hour, minute)

    if has_hint:
        return True, None
    return False, None


def _match_tomorrow(
    text: str,
    local_now: datetime,
    tz: tzinfo,
    explicit_time: tuple[int, int] | None = None,
) -> float | None:
    tomorrow = local_now.date() + timedelta(days=1)

    def _at(hour: int, minute: int = 0) -> float:
        if explicit_time is not None:
            hour, minute = explicit_time
        target = datetime(tomorrow.year, tomorrow.month, tomorrow.day, hour, minute, tzinfo=tz)
        return _hours_until(target, local_now, past_fallback=1.0)

    if (
        re.search(r"\b(?:tomorrow\s+morning|kal\s+subah)\b", text)
        or "कल सुबह" in text
    ):
        return _at(9)
    if (
        re.search(r"\b(?:tomorrow\s+afternoon|kal\s+dopahar)\b", text)
        or "कल दोपहर" in text
    ):
        return _at(14)
    if (
        re.search(r"\b(?:tomorrow\s+evening|kal\s+shaam|kal\s+sham)\b", text)
        or "कल शाम" in text
    ):
        return _at(18)
    if (
        re.search(r"\b(?:tomorrow\s+night|kal\s+raat)\b", text)
        or "कल रात" in text
    ):
        return _at(21)
    if re.search(r"\b(?:tomorrow|kal)\b", text) or "कल" in text:
        return _at(18)
    return None


def _match_today(
    text: str,
    local_now: datetime,
    tz: tzinfo,
    explicit_time: tuple[int, int] | None = None,
) -> float | None:
    today = local_now.date()

    def _at(hour: int, minute: int = 0) -> float:
        if explicit_time is not None:
            hour, minute = explicit_time
        target = datetime(today.year, today.month, today.day, hour, minute, tzinfo=tz)
        return _hours_until(target, local_now, past_fallback=1.0)

    if (
        re.search(r"\b(?:today\s+evening|this\s+evening|aaj\s+shaam|aaj\s+sham)\b", text)
        or "आज शाम" in text
    ):
        return _at(18)
    if (
        re.search(r"\b(?:tonight|today\s+night|aaj\s+raat)\b", text)
        or "आज रात" in text
    ):
        return _at(22)
    if (
        re.search(r"\b(?:end\s+of\s+day|by\s+eod|eod|today|aaj)\b", text)
        or "आज" in text
    ):
        if explicit_time is not None:
            return _at(explicit_time[0], explicit_time[1])
        if local_now.hour < 17:
            return _at(18, 0)
        return _at(23, 59)
    return None


def _match_relative_numeric(text: str) -> float | None:
    half_match = _HALF_UNIT_RE.search(text) or _HI_HALF_UNIT_RE.search(text)
    if half_match:
        unit = half_match.group("unit")
        if unit in {"hour", "hours", "hr", "hrs", "ghanta", "ghante", "घंटा", "घंटे"}:
            return 0.5
        if unit in {"day", "days", "din", "दिन"}:
            return 12.0
        if unit in {"week", "weeks", "hafta", "hafte", "हफ्ता", "हफ्ते"}:
            return 84.0

    match = _ASCII_NUM_UNIT_RE.search(text) or _HI_NUM_UNIT_RE.search(text)
    if not match:
        return None
    val = _parse_number(match.group("num"))
    if val is None or val <= 0:
        return None
    unit = match.group("unit")
    if unit in {"minute", "minutes", "min", "mins", "मिनट"}:
        return max(0.25, round(val / 60.0, 2))
    if unit in {"hour", "hours", "hr", "hrs", "ghanta", "ghante", "घंटा", "घंटे"}:
        return max(0.25, round(val, 2))
    if unit in {"day", "days", "din", "दिन"}:
        return round(val * 24.0, 2)
    if unit in {"week", "weeks", "hafta", "hafte", "hafton", "हफ्ता", "हफ्ते", "हफ्तों"}:
        return round(val * 168.0, 2)
    return None


def _match_weekday(
    text: str,
    local_now: datetime,
    tz: tzinfo,
    explicit_time: tuple[int, int] | None = None,
) -> float | None:
    match = _WEEKDAY_RE.search(text)
    if not match:
        return None
    target_wd = _WEEKDAYS.get(match.group("day"))
    if target_wd is None:
        return None
    hour, minute = explicit_time if explicit_time is not None else (18, 0)
    days_ahead = (target_wd - local_now.weekday()) % 7
    target_date = local_now.date() + timedelta(days=days_ahead)
    target = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=tz)
    if days_ahead == 0 and target <= local_now:
        target_date = local_now.date() + timedelta(days=7)
        target = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=tz)
    elif "next " in match.group(0) and days_ahead == 0:
        target_date = local_now.date() + timedelta(days=7)
        target = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=tz)
    return _hours_until(target, local_now, past_fallback=1.0)


def parse_deadline_phrase(
    phrase: str | None,
    tz_name: str | None = None,
    *,
    tz_offset_minutes: int | None = None,
    now: datetime | None = None,
) -> float | None:
    """Convert an English, Hindi, or Hinglish deadline phrase into hours from now.

    Calendar-based phrases like "tomorrow evening" resolve in the user's local
    timezone derived from `tz_name` (or standard UTC offset `tz_offset_minutes`).
    A naive `now` is treated as UTC. Returns None for missing, unclear, or
    unparseable time phrases.
    """
    if not isinstance(phrase, str):
        return None
    text = _normalize_phrase(phrase)
    if not text or text in _UNCLEAR_EXACT:
        return None

    tz = _resolve_tz(tz_name, tz_offset_minutes)
    base_now = now if now is not None else datetime.now(timezone.utc)
    if base_now.tzinfo is None:
        base_now = base_now.replace(tzinfo=timezone.utc)
    local_now = base_now.astimezone(tz)

    has_time_hint, explicit_time = _extract_explicit_time(text)
    if has_time_hint and explicit_time is None:
        return None

    if (
        re.search(r"\b(?:asap|right\s+now|immediately|urgent|abhi|turant)\b", text)
        or "अभी" in text
        or "तुरंत" in text
    ):
        return 1.0

    rel = _match_relative_numeric(text)
    if rel is not None:
        return rel

    tomorrow_hours = _match_tomorrow(text, local_now, tz, explicit_time)
    if tomorrow_hours is not None:
        return tomorrow_hours

    today_hours = _match_today(text, local_now, tz, explicit_time)
    if today_hours is not None:
        return today_hours

    weekday_hours = _match_weekday(text, local_now, tz, explicit_time)
    if weekday_hours is not None:
        return weekday_hours

    if explicit_time is not None:
        eh, em = explicit_time
        target = datetime(local_now.year, local_now.month, local_now.day, eh, em, tzinfo=tz)
        if target <= local_now:
            tomorrow = local_now.date() + timedelta(days=1)
            target = datetime(tomorrow.year, tomorrow.month, tomorrow.day, eh, em, tzinfo=tz)
        return _hours_until(target, local_now, past_fallback=1.0)

    if re.search(r"\b(?:this\s+week|is\s+hafte|iss\s+hafte)\b", text) or "इस हफ्ते" in text:
        return 72.0
    if re.search(r"\b(?:next\s+week|agle\s+hafte)\b", text) or "अगले हफ्ते" in text:
        return 144.0

    return None


def _strip_code_fence(text: str) -> str:
    match = _CODE_FENCE_RE.match(text)
    if match:
        return match.group(1)
    return text.strip()


def _parse_output_json(out_text: str) -> tuple[str | None, str | None]:
    cleaned = _strip_code_fence(out_text)
    try:
        parsed = json.loads(cleaned)
    except ValueError:
        return None, None
    if not isinstance(parsed, dict):
        return None, None

    task = parsed.get("task")
    if not isinstance(task, str) or not task.strip():
        return None, None

    raw_deadline = parsed.get("deadline_phrase")
    if not isinstance(raw_deadline, str):
        deadline_phrase: str | None = None
    else:
        stripped_deadline = raw_deadline.strip()
        if not stripped_deadline or stripped_deadline.lower() == "null":
            deadline_phrase = None
        else:
            deadline_phrase = stripped_deadline

    return task.strip(), deadline_phrase


async def dictate_task(
    file_bytes: bytes,
    filename: str,
    *,
    content_type: str = "audio/webm",
    tz_name: str | None = None,
    tz_offset_minutes: int | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> DictateTaskResult:
    """Transcribe a voice clip via Sarvam Dictate v2 and extract task and deadline."""
    cfg = settings or get_settings()

    if len(file_bytes) > MAX_AUDIO_BYTES:
        return DictateTaskResult(
            ok=False,
            task_text="",
            transcript="",
            error="audio_too_large",
        )
    if not file_bytes:
        return DictateTaskResult(
            ok=False,
            task_text="",
            transcript="",
            error="empty_audio",
        )

    if is_mock(cfg):
        mock_deadline = "tomorrow evening"
        return DictateTaskResult(
            ok=True,
            task_text="[MOCK] Add a cache to the product list endpoint",
            transcript="[MOCK] Add a cache to the product list endpoint by tomorrow evening",
            deadline_phrase=mock_deadline,
            hours_left=parse_deadline_phrase(
                mock_deadline,
                tz_name,
                tz_offset_minutes=tz_offset_minutes,
                now=now,
            ),
            deadline_unclear=False,
            degraded=False,
            no_speech=False,
            language_code="en-IN",
            error=None,
            mock=True,
        )

    safe_filename = (filename or "").strip() or "audio.webm"
    files = {"file": (safe_filename, file_bytes, content_type or "audio/webm")}
    form_data: dict[str, str] = {
        "language_code": "auto",
        "output_rules": OUTPUT_RULES,
    }

    data, err = await post_multipart(
        DICTATE_PATH,
        files=files,
        data=form_data,
        timeout=DICTATE_TIMEOUT,
        product="dictate",
        model=DICTATE_MODEL,
        retry=True,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )
    if data is None:
        return DictateTaskResult(
            ok=False,
            task_text="",
            transcript="",
            error=err or "dictate_failed",
        )

    raw_transcript = str(data.get("transcript") or "").strip()
    raw_text = str(data.get("text") or "").strip()
    top_degraded = data.get("degraded")
    raw_lang = data.get("language_code")
    lang = raw_lang.strip() if isinstance(raw_lang, str) and raw_lang.strip() else None

    if not raw_transcript and not raw_text:
        return DictateTaskResult(
            ok=True,
            task_text="",
            transcript="",
            no_speech=True,
            language_code=lang,
        )

    output: Any = data.get("output")
    out_degraded = output.get("degraded") if isinstance(output, dict) else None
    out_text = output.get("text") if isinstance(output, dict) else None

    if (
        bool(top_degraded)
        or bool(out_degraded)
        or not isinstance(out_text, str)
        or not out_text.strip()
    ):
        return DictateTaskResult(
            ok=True,
            task_text=raw_transcript or raw_text,
            transcript=raw_transcript,
            deadline_phrase=None,
            hours_left=None,
            deadline_unclear=True,
            degraded=True,
            language_code=lang,
        )

    task_text, deadline_phrase = _parse_output_json(out_text)
    if task_text is None:
        return DictateTaskResult(
            ok=True,
            task_text=raw_transcript or raw_text,
            transcript=raw_transcript,
            deadline_phrase=None,
            hours_left=None,
            deadline_unclear=True,
            degraded=True,
            language_code=lang,
        )

    hours_left = parse_deadline_phrase(
        deadline_phrase,
        tz_name,
        tz_offset_minutes=tz_offset_minutes,
        now=now,
    )
    deadline_unclear = hours_left is None

    return DictateTaskResult(
        ok=True,
        task_text=task_text,
        transcript=raw_transcript,
        deadline_phrase=deadline_phrase,
        hours_left=hours_left,
        deadline_unclear=deadline_unclear,
        degraded=False,
        no_speech=False,
        language_code=lang,
    )
