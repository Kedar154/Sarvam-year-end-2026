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
    return bool(re.search(
        r"\b(build|implement|create|add|fix|write|develop|refactor|i need|i want)\b|\bdeadline\s*:"
        r"|^\s*(?:(?:please|can you|could you|help me(?: to)?)\s+)*(train|fit|evaluate|predict|compare|analy[sz]e|design|test|debug|optimi[sz]e|prepare|generate|set up)\b",
        text, re.I,
    ))


def parse_deadline_hours(text: str) -> float | None:
    match = re.search(
        r"\b(?:deadline|due)\s*(?::|is|in|by)?\s*(?:within\s+|in\s+)?(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|days?|d|weeks?|wks?|w)\b",
        text,
        re.I,
    )
    if not match:
        match = re.search(
            r"\b(?:finish|deliver|complete|ship|(?:i|we)\s+need\s+(?:it|this|the\s+(?:task|project|work|implementation)))\b"
            r"[^.!?;\n]{0,80}?\b(?:in|within)\s+(\d+(?:\.\d+)?)\s*(hours?|hrs?|minutes?|mins?|days?|weeks?|wks?)\b",
            text,
            re.I,
        )
    if match:
        amount, unit = float(match.group(1)), match.group(2).lower()
        if unit.startswith("m"):
            return max(0.0, amount / 60)
        if unit.startswith("d"):
            return max(0.0, amount * 24)
        if unit.startswith("w"):
            return max(0.0, amount * 168)
        return max(0.0, amount)
    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})(?:[T\s](\d{2}:\d{2}))?\b", text)
    if date_match:
        try:
            iso = f"{date_match.group(1)}T{date_match.group(2) or '23:59'}:00+00:00"
            due = datetime.fromisoformat(iso)
            delta_hours = (due - datetime.now(timezone.utc)).total_seconds() / 3600
            if delta_hours > 0:
                return round(delta_hours, 2)
        except ValueError:
            pass
    if re.search(r"\b(no\s+(?:rush|deadline|hurry)|flexible(?:\s+deadline)?|whenever)\b", text, re.I):
        return 168.0
    if re.search(r"\b(tomorrow|next\s+day)\b", text, re.I):
        return 24.0
    if re.search(r"\b(eod|end\s+of\s+day|tonight|today|asap|right\s+now|immediately|urgent)\b", text, re.I):
        return 4.0 if re.search(r"\b(today|eod|end\s+of\s+day|tonight)\b", text, re.I) else 1.0
    return None


def parse_short_deadline_hours(text: str) -> float | None:
    parsed = parse_deadline_hours(text)
    if parsed is not None:
        return parsed
    match = re.search(r"^\s*(?:in\s+|within\s+)?(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|days?|d|weeks?|wks?|w)\b", text, re.I)
    if not match:
        # Accept a standalone duration clause in a short intake reply, but
        # never a duration embedded in a feature requirement.
        match = re.search(
            r"(?:^|[,;])\s*(?:in\s+|within\s+)?(\d+(?:\.\d+)?)\s*"
            r"(hours?|hrs?|h|minutes?|mins?|m|days?|d|weeks?|wks?|w)\b"
            r"(?:\s+from\s+now)?(?=\s*(?:[,;.]|$))", text, re.I,
        )
    if not match:
        return None
    amount, unit = float(match.group(1)), match.group(2).lower()
    if unit.startswith("m"):
        return max(0.0, amount / 60)
    if unit.startswith("d"):
        return max(0.0, amount * 24)
    if unit.startswith("w"):
        return max(0.0, amount * 168)
    return max(0.0, amount)


def parse_impact(text: str, *, allow_short: bool = False) -> tuple[float, TaskType] | None:
    # Remove negated risk mentions, keeping independent positive risks intact.
    # A personal project can still have genuine payment or data-loss impact.
    risk_mentions = (
        r"high\s+(?:impact|risk)|critical(?:\s+impact|\s+system|\s+path)?|severe|major\s+impact|"
        r"production(?:\s+grade|\s+system|\s+app|\s+env)?|prod|customer[\s-]facing|"
        r"billing|payments?|security\s+critical|data\s+loss"
    )
    positive_text = re.sub(
        rf"\b(?:no|not|without|isn't|isn’t)\s+(?:(?:a|the|any|risk\s+of)\s+)?(?:{risk_mentions})\b",
        " ", text, flags=re.I,
    )
    if re.search(
        r"\b(high\s+(?:impact|risk)|critical(?:\s+impact|\s+system|\s+path)?|severe|major\s+impact|production(?:\s+grade|\s+system|\s+app|\s+env)?|customer[\s-]facing|billing|payments?|security\s+critical|data\s+loss)\b",
        positive_text,
        re.I,
    ):
        task_type: TaskType = "production" if re.search(r"\b(production|prod|customer[\s-]facing|billing|payments?)\b", positive_text, re.I) else "staging"
        return (0.9, task_type)
    if re.search(
        r"\b(medium\s+(?:impact|risk)|moderate\s+(?:impact|risk)|affects?\s+others|shared\s+(?:service|tool|repo|system)|internal\s+tool|staging)\b",
        text,
        re.I,
    ):
        return (0.65, "staging")
    if re.search(
        r"\b(low\s+(?:impact|risk)|minimal\s+(?:impact|risk)|safe\s+to\s+experiment|no\s+(?:production|prod)\s+impact|personal\s+(?:project|scratch|learning|repo|experiment)|practice(?:\s+project)?|learning\s+project|sandbox|throwaway|toy\s+project)\b",
        text,
        re.I,
    ):
        return (0.35, "personal")
    if allow_short:
        if re.search(r"\b(high|critical|prod|production)\b", positive_text, re.I):
            return (0.9, "production")
        if re.search(r"\b(medium|moderate|med|staging)\b", text, re.I):
            return (0.65, "staging")
        if re.search(r"\b(low|none|minor|personal|practice|safe)\b", text, re.I):
            return (0.35, "personal")
    return None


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
