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
MAX_AUDIO_BYTES = 10 * 1024 * 1024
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
    "eleven": 11.0,
    "twelve": 12.0,
    "fifteen": 15.0,
    "twenty": 20.0,
    "thirty": 30.0,
    "forty": 40.0,
    "forty-five": 45.0,
    "couple": 2.0,
    "dedh": 1.5,
    "dhai": 2.5,
    "thirteen": 13.0,
    "fourteen": 14.0,
    "sixteen": 16.0,
    "seventeen": 17.0,
    "eighteen": 18.0,
    "nineteen": 19.0,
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
    "nau": 9.0,
    "das": 10.0,
    "gyarah": 11.0,
    "barah": 12.0,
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
    "नौ": 9.0,
    "दस": 10.0,
    "डेढ़": 1.5,
    "ढाई": 2.5,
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

# Longest first, so "forty-five" wins over "forty" and "seventeen" is never read as "seven".
_NUM_PATTERN = "|".join(
    [r"\d+(?:\.\d+)?"] + sorted((re.escape(w) for w in _NUMBER_WORDS if w.isascii()), key=len, reverse=True)
)
_HI_NUM_PATTERN = "|".join(
    [r"\d+(?:\.\d+)?"] + sorted((re.escape(w) for w in _NUMBER_WORDS if not w.isascii()), key=len, reverse=True)
)
_UNIT_PATTERN = r"minutes?|mins?|hours?|hrs?|ghante|ghanta|days?|din|weeks?|hafte|hafta|hafton"

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
_WS_RE = re.compile(r"\s+")

# "two and a half hours", "2 and half days"
_AND_HALF_UNIT_RE = re.compile(
    rf"\b(?P<num>{_NUM_PATTERN})\s+and\s+(?:a\s+)?half\s+(?P<unit>{_UNIT_PATTERN})\b"
)
# "an hour and a half", "a day and a half"
_UNIT_AND_HALF_RE = re.compile(
    rf"\b(?P<num>{_NUM_PATTERN})\s+(?P<unit>{_UNIT_PATTERN})\s+and\s+a\s+half\b"
)
# "1 hour 30 minutes", "2 days and 4 hours"
_COMPOUND_RE = re.compile(
    rf"\b(?P<num>{_NUM_PATTERN})\s+(?P<unit>{_UNIT_PATTERN}),?\s+(?:and\s+|aur\s+)?"
    rf"(?P<num2>{_NUM_PATTERN})\s+(?P<unit2>{_UNIT_PATTERN})\b"
)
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
    r"(?:\d+\s*:\s*\d+|\b\d+\s*(?:a\.?m\.?|p\.?m\.?|baje|o'?clock)\b|\d+\s*बजे|\bat\s+\d{1,2}\b)"
)

_ASCII_NUM_UNIT_RE = re.compile(
    rf"\b(?P<num>{_NUM_PATTERN})\s+(?:of\s+)?(?P<unit>{_UNIT_PATTERN})\b"
)
_HI_NUM_UNIT_RE = re.compile(
    rf"(?P<num>{_HI_NUM_PATTERN})\s*(?P<unit>मिनट|घंटे|घंटा|दिन|हफ्ते|हफ्ता|हफ्तों)"
)

# Words that name a clock time. Only used with a day or "at"/"by", see _extract_explicit_time.
_NOON_RE = re.compile(r"\b(?:noon|midday)\b")
_MIDNIGHT_RE = re.compile(r"\bmidnight\b")
_TONIGHT_RE = re.compile(r"\b(?:tonight|today\s+night|aaj\s+raat|aaj\s+ki\s+raat)\b|आज रात")
_DAY_AFTER_TOMORROW_RE = re.compile(r"\b(?:day\s+after\s+tomorrow|parso|parson)\b|परसों")
_NOT_URGENT_RE = re.compile(r"\b(?:not|isn'?t|no)\s+(?:that\s+|so\s+|very\s+)?(?:urgent|asap|immediate(?:ly)?)\b")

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
    if tz_offset_minutes is not None and not -720 <= tz_offset_minutes <= 840:
        tz_offset_minutes = None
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
    text = _WS_RE.sub(" ", phrase.strip().lower())
    return re.sub(r"(?<=\d)\s*o['’]?clock(?=\s*[ap]\.?m\.?\b)", " ", text)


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

    if _NOON_RE.search(text):
        return True, (12, 0)
    if _MIDNIGHT_RE.search(text):
        return True, (0, 0)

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
            # A bare "5 baje" is almost always the afternoon. "9 baje" stays the morning.
            hour24 = hour + 12 if 1 <= hour <= 6 else hour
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

    named = re.search(r"\b(noon|midnight)\b", text)
    if named:
        return True, (12 if named.group(1) == "noon" else 0, 0)
    # A bare clock hour lacks an AM/PM signal, so leave the deadline for review.
    if has_hint:
        return True, None
    return False, None


def _match_tomorrow(
    text: str,
    local_now: datetime,
    tz: tzinfo,
    explicit_time: tuple[int, int] | None = None,
) -> float | None:
    is_day_after = bool(_DAY_AFTER_TOMORROW_RE.search(text))
    tomorrow = local_now.date() + timedelta(days=2 if is_day_after else 1)

    def _at(hour: int, minute: int = 0) -> float:
        if explicit_time is not None:
            hour, minute = explicit_time
        target = datetime(tomorrow.year, tomorrow.month, tomorrow.day, hour, minute, tzinfo=tz)
        return _hours_until(target, local_now, past_fallback=1.0)

    says_tomorrow = is_day_after or bool(re.search(r"\b(?:tomorrow|kal)\b", text)) or "कल" in text
    if not says_tomorrow:
        return None
    if explicit_time is not None and explicit_time[0] < 5 and re.search(r"\b(?:night|raat|midnight)\b|रात", text):
        # "tomorrow night at 12" is the end of that day, not its start.
        tomorrow += timedelta(days=1)
        return _at(0)
    if (
        re.search(r"\b(?:tomorrow\s+morning|(?:kal|parso)\s+subah)\b", text)
        or "कल सुबह" in text
        or "परसों सुबह" in text
    ):
        return _at(9)
    if (
        re.search(r"\b(?:tomorrow\s+afternoon|(?:kal|parso)\s+dopahar)\b", text)
        or "कल दोपहर" in text
        or "परसों दोपहर" in text
    ):
        return _at(14)
    if (
        re.search(r"\b(?:tomorrow\s+evening|(?:kal|parso)\s+sha?am|(?:kal|parso)\s+sham)\b", text)
        or "कल शाम" in text
        or "परसों शाम" in text
    ):
        return _at(18)
    if (
        re.search(r"\b(?:tomorrow\s+night|(?:kal|parso)\s+raat)\b", text)
        or "कल रात" in text
        or "परसों रात" in text
    ):
        return _at(21)
    if is_day_after or re.search(r"\b(?:tomorrow|kal)\b", text) or "कल" in text:
        return _at(18)
    return None


def _match_today(
    text: str,
    local_now: datetime,
    tz: tzinfo,
    explicit_time: tuple[int, int] | None = None,
) -> float | None:
    today = local_now.date()
    if explicit_time is not None and explicit_time[0] < 5:
        # "tonight at 12 am" and "aaj raat 2 baje" are after midnight, so they fall on the next date.
        if _TONIGHT_RE.search(text) or _MIDNIGHT_RE.search(text):
            if local_now.hour >= 5:
                today += timedelta(days=1)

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
    compound = _COMPOUND_RE.search(text)
    if compound:
        first = _to_hours(_parse_number(compound.group("num")) or 0.0, compound.group("unit"))
        second = _to_hours(_parse_number(compound.group("num2")) or 0.0, compound.group("unit2"))
        return round((first or 0.0) + (second or 0.0), 2)

    and_half = _AND_HALF_UNIT_RE.search(text) or _UNIT_AND_HALF_RE.search(text)
    if and_half:
        whole = _parse_number(and_half.group("num"))
        return _to_hours((whole or 0.0) + 0.5, and_half.group("unit"))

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
    return _to_hours(val, match.group("unit"))


def _to_hours(val: float, unit: str) -> float | None:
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
    if "next " in match.group(0):
        days_ahead = 7 - local_now.weekday() + target_wd
    target_date = local_now.date() + timedelta(days=days_ahead)
    target = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=tz)
    if days_ahead == 0 and target <= local_now:
        target_date = local_now.date() + timedelta(days=7)
        target = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=tz)
    elif "next " in match.group(0) and target_date <= local_now.date() + timedelta(days=6 - local_now.weekday()):
        # "next Friday" on a Tuesday is the Friday of next week, not the one in three days.
        target_date += timedelta(days=7)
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

    # "not urgent, by friday" is about Friday, not about urgent.
    text = _normalize_phrase(_NOT_URGENT_RE.sub(" ", text)).strip(" ,.;")
    if not text or text in _UNCLEAR_EXACT:
        return None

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

    weekend = re.search(r"\b(next\s+|agle\s+)?weekend\b", text)
    if weekend:
        # Saturday evening. On a weekend, "this weekend" means Sunday evening.
        hour, minute = explicit_time if explicit_time is not None else (18, 0)
        days_ahead = (5 - local_now.weekday()) % 7
        if local_now.weekday() >= 5 and not weekend.group(1):
            days_ahead = 6 - local_now.weekday()
        elif weekend.group(1):
            days_ahead = days_ahead or 7
            if local_now.weekday() < 5:
                days_ahead += 7
        day = local_now.date() + timedelta(days=days_ahead)
        return _hours_until(datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz), local_now)

    if re.search(r"\b(?:end\s+of\s+(?:the\s+|this\s+)?month|month\s+end|mahine\s+ke\s+(?:end|aakhir|ant))\b", text):
        first_next = (local_now.date().replace(day=1) + timedelta(days=32)).replace(day=1)
        day = first_next - timedelta(days=1)
        return _hours_until(datetime(day.year, day.month, day.day, 18, 0, tzinfo=tz), local_now)
    if re.search(r"\b(?:next\s+month|agle\s+mahine)\b", text) or "अगले महीने" in text:
        return 720.0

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
