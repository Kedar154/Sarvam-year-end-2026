from __future__ import annotations

import re
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from schemas import TaskType, TeachDecideRequest


class TaskIntake(BaseModel):
    topic: str | None = Field(default=None, max_length=160)
    deadline_at: datetime
    task_type: TaskType | None = None
    risk_score: float = Field(ge=0, le=1)


def _infer_topic(text: str, raw_topic: str) -> str:
    topic = raw_topic.strip().lower()
    if topic == "general_engineering":
        if re.search(r"\b(linear regression|least squares|ordinary least squares)\b", text, re.I):
            return "linear_regression"
        if re.search(r"\b(ttl|cache|caching)\b", text, re.I):
            return "caching"
    return topic


def is_task_request(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if re.search(
        r"^\s*(?:i\s+want\s+you\s+to\s+tell\s+me|tell\s+me|explain|what\s+(?:are|were)\s+we|are\s+we\s+on\s+the\s+same\s+page)\b",
        stripped,
        re.I,
    ) and not re.search(
        r"\b(?:please\s+|now\s+|i\s+want\s+you\s+to\s+)?(?:build|implement|create|write|add|fix|refactor)\s+(?:a|an|the|this|my)\b",
        stripped,
        re.I,
    ):
        return False
    return bool(re.search(
        r"\b(build|implement|create|add|fix|write|develop|refactor)\b|\b(?:dead\s*line|dealdine|deadlien|dedline)\s*:"
        r"|\bi\s+(?:need|want)\s+(?:(?:to|you\s+to)\s+(?:build|implement|create|make|add|fix|write|develop|refactor|train|fit|evaluate|predict|compare|analy[sz]e|design|test|debug|optimi[sz]e|prepare|generate|set\s+up)\b|(?:a|an|some|the)\s+(?!try\b|retry\b|check\b|look\b)[a-z])"
        r"|^\s*(?:(?:please|can you|could you|help me(?: to)?)\s+)*(train|fit|evaluate|predict|compare|analy[sz]e|design|test|debug|optimi[sz]e|prepare|generate|set up)\b",
        stripped, re.I,
    ))


_WORD_NUMBERS: dict[str, float] = {
    "a": 1.0,
    "an": 1.0,
    "one": 1.0,
    "two": 2.0,
    "couple": 2.0,
    "three": 3.0,
    "few": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "twelve": 12.0,
    "fourteen": 14.0,
}

_WEEKDAYS: dict[str, int] = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

_QTY_PAT = (
    r"(?:"
    r"\d+(?:\.\d+)?(?:\s*(?:-|to)\s*\d+(?:\.\d+)?)?"
    r"|a\s+couple\s+of|couple\s+of|a\s+few|few"
    r"|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fourteen|an|a"
    r")"
)
_UNIT_PAT = r"(?:hours?|hrs?|h|minutes?|mins?|m|days?|d|weeks?|wks?|w)"
_LONG_UNIT_PAT = r"(?:hours?|hrs?|minutes?|mins?|days?|weeks?|wks?)"


def _parse_quantity(raw: str) -> float | None:
    cleaned = re.sub(r"\s+", " ", raw.strip().lower())
    range_match = re.match(r"^(\d+(?:\.\d+)?)\s*(?:-|to)\s*\d+(?:\.\d+)?$", cleaned)
    if range_match:
        return float(range_match.group(1))
    if re.match(r"^\d+(?:\.\d+)?$", cleaned):
        return float(cleaned)
    if cleaned in ("a couple of", "couple of"):
        return 2.0
    if cleaned in ("a few", "few"):
        return 3.0
    return _WORD_NUMBERS.get(cleaned)


def _to_hours(amount: float, unit: str) -> float:
    u = unit.lower()
    if u.startswith("m"):
        return max(0.0, amount / 60.0)
    if u.startswith("d"):
        return max(0.0, amount * 24.0)
    if u.startswith("w"):
        return max(0.0, amount * 168.0)
    return max(0.0, amount)


def _strip_feature_durations(text: str) -> str:
    cleaned = re.sub(
        rf"\b(?:expire[sd]?|ttl|time[\s-]?to[\s-]?live|timeout|timed?\s+out|cooldown|backoff|debounce|throttle|refresh(?:es|ed)?|poll(?:s|ing)?|retry|retries|retrying|window|interval)\b"
        rf"[^.!?,;\n]{{0,35}}?\b(?:in|after|within|of|for|every)?\s*{_QTY_PAT}\s*{_UNIT_PAT}(?:\s+later)?\b",
        " ",
        text,
        flags=re.I,
    )
    cleaned = re.sub(
        rf"\bevery\s+{_QTY_PAT}\s*{_UNIT_PAT}\b",
        " ",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(
        r"\bdue\s+to\b[^.!?,;\n]{0,70}",
        " ",
        cleaned,
        flags=re.I,
    )
    return cleaned


def parse_deadline_hours(text: str, *, now: datetime | None = None) -> float | None:
    ref_now = now or datetime.now(timezone.utc)
    cleaned = _strip_feature_durations(text)
    candidates: list[tuple[int, float]] = []

    for match in re.finditer(
        rf"\b(?:dead\s*line|dealdine|deadlien|dedline|due(?!\s+to\b))\b[^.!?,;\n]{{0,35}}?\b(?:within\s+|in\s+|about\s+|around\s+)?({_QTY_PAT})\s*({_UNIT_PAT})\b",
        cleaned,
        re.I,
    ):
        qty = _parse_quantity(match.group(1))
        if qty is not None:
            candidates.append((match.start(), _to_hours(qty, match.group(2))))

    for match in re.finditer(
        r"\b(?:dead\s*line|dealdine|deadlien|dedline|due(?!\s+to\b)|make\s+(?:it|that)|need\s+(?:it|this)|finish|deliver|ship)\b[^.!?,;\n]{0,40}?\bhalf(?:\s+an?)?\s+hour\b",
        cleaned,
        re.I,
    ):
        candidates.append((match.start(), 0.5))

    for match in re.finditer(
        rf"\b(?:finish|deliver|complete|ship|submit|get\s+(?:it|this)\s+done|(?:i|we)\s+(?:need|have|got)\s+(?:it|this|the\s+(?:task|project|work|implementation)|about|around)?)\b"
        rf"[^.!?;\n]{{0,80}}?\b(?:in|within|for|is)?\s*({_QTY_PAT})\s*({_LONG_UNIT_PAT})\b",
        cleaned,
        re.I,
    ):
        qty = _parse_quantity(match.group(1))
        if qty is not None:
            candidates.append((match.start(), _to_hours(qty, match.group(2))))

    for match in re.finditer(
        rf"\b(?:make\s+(?:it|that)|change(?:d)?\s+(?:it\s+|the\s+deadline\s+)?to|move(?:d)?\s+(?:it\s+|the\s+deadline\s+)?to)\s+(?:within\s+|in\s+)?({_QTY_PAT})\s*({_UNIT_PAT})\b",
        cleaned,
        re.I,
    ):
        qty = _parse_quantity(match.group(1))
        if qty is not None:
            candidates.append((match.start(), _to_hours(qty, match.group(2))))

    for match in re.finditer(
        rf"\b({_QTY_PAT})\s*({_LONG_UNIT_PAT})\s+(?:from\s+now|later|after|left|remaining|to\s+(?:finish|deliver|ship|complete|go)|deadline)\b",
        cleaned,
        re.I,
    ):
        qty = _parse_quantity(match.group(1))
        if qty is not None:
            candidates.append((match.start(), _to_hours(qty, match.group(2))))

    for match in re.finditer(r"\b(\d{4}-\d{2}-\d{2})(?:[T\s](\d{2}:\d{2}))?\b", cleaned):
        try:
            iso = f"{match.group(1)}T{match.group(2) or '23:59'}:00+00:00"
            due = datetime.fromisoformat(iso)
            delta_hours = (due - ref_now).total_seconds() / 3600
            if delta_hours > 0:
                candidates.append((match.start(), round(delta_hours, 2)))
        except ValueError:
            pass

    for match in re.finditer(r"\b(no\s+(?:rush|deadline|hurry)|flexible(?:\s+deadline)?|whenever|next\s+week)\b", cleaned, re.I):
        candidates.append((match.start(), 168.0))

    for match in re.finditer(r"\b(?:this|by\s+(?:the\s+)?)\s*weekend\b", cleaned, re.I):
        days_until_sat = (5 - ref_now.weekday()) % 7
        candidates.append((match.start(), float(max(24, (days_until_sat or 2) * 24))))

    for match in re.finditer(
        r"\b(by|before|next|this)\s+(monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun)\b",
        cleaned,
        re.I,
    ):
        prefix = match.group(1).lower()
        target_wd = _WEEKDAYS[match.group(2).lower()]
        delta_days = (target_wd - ref_now.weekday()) % 7
        if delta_days == 0:
            delta_days = 7
        elif prefix == "next" and delta_days <= 2:
            delta_days += 7
        candidates.append((match.start(), float(delta_days * 24)))

    for match in re.finditer(r"\b(tomorrow|next\s+day)\b", cleaned, re.I):
        candidates.append((match.start(), 24.0))

    for match in re.finditer(r"\b(eod|end\s+of\s+day|tonight|today|asap|right\s+now|immediately|urgent)\b", cleaned, re.I):
        val = 4.0 if re.search(r"\b(today|eod|end\s+of\s+day|tonight)\b", match.group(0), re.I) else 1.0
        candidates.append((match.start(), val))

    if not candidates:
        return None
    # Prefer the latest deadline mention so mid-message corrections override earlier values.
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def parse_short_deadline_hours(text: str, *, now: datetime | None = None) -> float | None:
    parsed = parse_deadline_hours(text, now=now)
    if parsed is not None:
        return parsed
    cleaned = _strip_feature_durations(text)
    if re.search(r"^\s*half(?:\s+an?)?\s+hour\b", cleaned, re.I):
        return 0.5
    match = re.search(rf"^\s*(?:in\s+|within\s+)?({_QTY_PAT})\s*({_UNIT_PAT})\b", cleaned, re.I)
    if not match:
        # Accept a standalone duration clause in a short intake reply, but
        # never a duration embedded in a feature requirement.
        match = re.search(
            rf"(?:^|[,;])\s*(?:in\s+|within\s+)?({_QTY_PAT})\s*({_UNIT_PAT})\b"
            r"(?:\s+from\s+now)?(?=\s*(?:[,;.]|$))",
            cleaned,
            re.I,
        )
    if not match:
        return None
    qty = _parse_quantity(match.group(1))
    if qty is None:
        return None
    return _to_hours(qty, match.group(2))


def _parse_impact_clause(text: str, *, allow_short: bool = False) -> tuple[float, TaskType] | None:
    # Remove negated risk mentions, keeping independent positive risks intact.
    # A personal project can still have genuine payment or data-loss impact.
    risk_mentions = (
        r"high\s+(?:impact|risk)|critical(?:\s+impact|\s+system|\s+path)?|severe|major\s+impact|"
        r"production(?:\s+grade|\s+system|\s+app|\s+env|\s+impact)?|prod(?:\s+impact)?|customer[\s-]facing|"
        r"live\s+users?|real\s+(?:users?|customers?)|billing|payments?|checkout|security\s+critical|data\s+loss|"
        r"auth(?:entication)?\s+(?:flow|service|system)|database\s+migration"
    )
    positive_text = re.sub(
        rf"\b(?:no|not|without|non|zero|isn't|isn’t|won't\s+affect)\s*(?:-\s*)?(?:(?:a|the|any|risk\s+of)\s+)?(?:{risk_mentions})\b",
        " ", text, flags=re.I,
    )
    if re.search(
        r"\b(high\s+(?:impact|risk)|critical(?:\s+impact|\s+system|\s+path)?|severe|major\s+impact|"
        r"production(?:\s+grade|\s+system|\s+app|\s+env|\s+bug|\s+incident|\s+outage|\s+fix|\s+deploy)?|"
        r"deploy(?:ing)?\s+to\s+prod|prod\s+(?:bug|incident|outage|fix|deploy|env)|"
        r"customer[\s-]facing|live\s+users?|real\s+(?:users?|customers?)|"
        r"billing|payments?|checkout|auth(?:entication)?\s+(?:flow|service|system)|login\s+(?:flow|system)|"
        r"database\s+migration|security\s+critical|data\s+loss)\b",
        positive_text,
        re.I,
    ):
        task_type: TaskType = (
            "production"
            if re.search(
                r"\b(production|prod|customer[\s-]facing|live\s+users?|real\s+(?:users?|customers?)|billing|payments?|checkout|auth(?:entication)?\s+(?:flow|service|system)|login\s+(?:flow|system)|database\s+migration)\b",
                positive_text,
                re.I,
            )
            else "staging"
        )
        return (0.9, task_type)
    if re.search(
        r"\b(medium\s+(?:impact|risk)|moderate\s+(?:impact|risk)|affects?\s+others|shared\s+(?:service|tool|repo|system)|"
        r"internal\s+tool|team\s+(?:tool|project|repo|service)|qa\s+env(?:ironment)?|pre[\s-]?prod|staging)\b",
        text,
        re.I,
    ):
        return (0.65, "staging")
    if re.search(
        r"\b(low\s+(?:impact|risk)|minimal\s+(?:impact|risk)|zero\s+impact|safe\s+to\s+experiment|"
        r"no\s+(?:production|prod)\s+impact|non[\s-]?prod(?:uction)?|"
        r"personal\s+(?:project|scratch|learning|repo|experiment)|side\s+project|"
        r"college\s+(?:assignment|project)|university\s+(?:assignment|project)|homework|class\s+assignment|"
        r"hackathon(?:\s+(?:demo|project))?|self[\s-]?study|demo\s+project|prototype|"
        r"just\s+(?:learning|experimenting|testing|playing\s+around)|local\s+(?:only|experiment|demo|script)|"
        r"practice(?:\s+project)?|learning\s+project|sandbox|throwaway|toy\s+project)\b",
        text,
        re.I,
    ):
        return (0.35, "personal")
    if allow_short:
        if re.search(r"\b(high|critical|prod|production)\b", positive_text, re.I):
            return (0.9, "production")
        if re.search(r"\b(medium|moderate|med|staging)\b", text, re.I):
            return (0.65, "staging")
        if re.search(r"\b(low|none|minor|personal|practice|safe|assignment|homework|hackathon|demo)\b", text, re.I):
            return (0.35, "personal")
    return None


def parse_impact(text: str, *, allow_short: bool = False) -> tuple[float, TaskType] | None:
    # If the user explicitly corrects impact mid-message ("actually, it's for production"),
    # evaluate the correction clause first.
    corrections = list(re.finditer(r"\b(?:actually|scratch\s+that|correction\s*:)\b", text, re.I))
    if corrections:
        tail = text[corrections[-1].end():]
        tail_result = _parse_impact_clause(tail, allow_short=allow_short)
        if tail_result is not None:
            return tail_result
    return _parse_impact_clause(text, allow_short=allow_short)


def extract_chat_intake(text: str, headers, *, allow_short: bool = False) -> dict:
    def header_number(name: str) -> float | None:
        raw = headers.get(name)
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    deadline_hours = header_number("x-loka-deadline-hours")
    if deadline_hours is None:
        deadline_hours = parse_short_deadline_hours(text) if allow_short else parse_deadline_hours(text)

    risk_score = header_number("x-loka-risk-score")
    task_type = headers.get("x-loka-task-type")
    if task_type not in ("personal", "staging", "production"):
        task_type = None
    if risk_score is None or task_type is None:
        inferred = parse_impact(text, allow_short=allow_short)
        if inferred is not None:
            if risk_score is None:
                risk_score = inferred[0]
            if task_type is None:
                task_type = inferred[1]
    return {
        "deadline_hours": max(0.0, deadline_hours) if deadline_hours is not None else None,
        "risk_score": max(0.0, min(1.0, risk_score)) if risk_score is not None else None,
        "task_type": task_type,
    }


def missing_intake_fields(fields: dict) -> list[str]:
    missing: list[str] = []
    if fields.get("deadline_hours") is None:
        missing.append("deadline")
    if fields.get("risk_score") is None:
        missing.append("impact")
    return missing


def intake_request(user_id: str, text: str, headers, defaults, metadata: dict | None = None) -> TeachDecideRequest:
    if metadata is not None:
        selected = TaskIntake.model_validate(metadata)
        if selected.deadline_at.tzinfo is None or selected.deadline_at <= datetime.now(timezone.utc):
            raise ValueError("Choose a deadline in the future, including its timezone.")
        if selected.topic is not None and not selected.topic.strip():
            raise ValueError("Topic cannot be empty.")
        topic = selected.topic.strip() if selected.topic is not None else _infer_topic(text, defaults.topic)
        task_type = selected.task_type if selected.task_type is not None else defaults.task_type
        return TeachDecideRequest(
            user_id=user_id,
            task_description=text,
            topic=topic,
            deadline_at=selected.deadline_at,
            task_type=task_type,
            risk_score=selected.risk_score,
        )
    topic = _infer_topic(text, headers.get("x-loka-topic", defaults.topic))
    extracted = extract_chat_intake(text, headers)
    skill = headers.get("x-loka-skill-level")
    return TeachDecideRequest(
        user_id=user_id, task_description=text, topic=topic,
        skill_level=float(skill) if skill is not None else None,
        risk_score=extracted["risk_score"] if extracted["risk_score"] is not None else defaults.risk_score,
        task_type=extracted["task_type"] if extracted["task_type"] is not None else defaults.task_type,
        deadline_hours=extracted["deadline_hours"] if extracted["deadline_hours"] is not None else defaults.deadline_hours,
    )
