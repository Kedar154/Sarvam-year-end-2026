"""Skill score, familiarity and confidence. Pure functions, no AI calls."""
import math
from dataclasses import dataclass

HALF_LIFE_DAYS = 45
WEIGHTS = {
    "tests_passed": 1.5,
    "design": 1.0,
    "explain": 1.0,
    "self_rating": 1.0,
    "past_work": 0.5,
    "ai_wrote": 0.0,
}
SELF_RATING = {1: 0.2, 2: 0.5, 3: 0.8}
MAX_TASK_WEIGHT = 1.0
PAST_WORK_MAX_RESULT = 0.65


@dataclass(frozen=True)
class Evidence:
    kind: str
    result: float      # 0.0 to 1.0, before hints
    age_days: float
    hints: int = 0
    task_id: str | None = None
    practice: bool = True   # False for a level check: it shows knowledge, not recent practice

    @property
    def value(self) -> float:
        raw_res = self.result if math.isfinite(self.result) else 0.0
        clamped = max(0.0, min(1.0, raw_res))
        if self.kind == "past_work":
            clamped = min(PAST_WORK_MAX_RESULT, clamped)
        hints = max(0, int(self.hints))
        return clamped * max(0.0, 1 - 0.25 * hints)


def _effective_weights(evidence):
    task_raw = {}
    for e in evidence:
        w = WEIGHTS.get(e.kind, 0.0)
        if e.task_id is not None and e.kind not in {"self_rating", "past_work"} and w > 0:
            task_raw[e.task_id] = task_raw.get(e.task_id, 0.0) + w
    weights = []
    for e in evidence:
        raw = WEIGHTS.get(e.kind, 0.0)
        if e.task_id is not None and e.kind not in {"self_rating", "past_work"} and raw > 0:
            total_raw = task_raw[e.task_id]
            if total_raw > MAX_TASK_WEIGHT:
                raw *= MAX_TASK_WEIGHT / total_raw
        weights.append(raw * 0.5 ** (max(0.0, e.age_days) / HALF_LIFE_DAYS))
    return weights


def _totals(evidence):
    n = total = 0.0
    for e, w in zip(evidence, _effective_weights(evidence)):
        n += w
        total += w * e.value
    return n, total


def assess(evidence):
    """evidence is oldest first. Returns score 0-100, confidence 0-1, times_done, days_since."""
    ev = [e for e in evidence if WEIGHTS.get(e.kind, 0.0) > 0 and math.isfinite(e.result)]
    if not ev:
        return {"score": 0.0, "confidence": 0.0, "times_done": 0, "days_since": None}
    n, total = _totals(ev)
    if n <= 0.0:
        return {"score": 0.0, "confidence": 0.0, "times_done": 0, "days_since": None}
    misses = []
    for i in range(len(ev) - 1, 0, -1):    # newest first; only the last 5 are used
        if len(misses) == 5:
            break
        pn, pt = _totals(ev[:i])
        if pn > 0.0:
            misses.append(abs(ev[i].value - pt / pn))
    recent = misses[::-1]
    agreement = 1 - sum(recent) / len(recent) if recent else 1.0
    done = [e for e in ev if e.practice and e.kind not in {"self_rating", "past_work"}]
    distinct_tasks = {e.task_id for e in done if e.task_id is not None}
    unlinked_done = sum(1 for e in done if e.task_id is None)
    raw_days = min((e.age_days for e in done), default=None)
    return {
        "score": round(max(0.0, min(100.0, 100 * total / n)), 1),
        "confidence": round(n / (n + 4) * agreement, 3),
        "times_done": len(distinct_tasks) + unlinked_done,
        "days_since": max(0.0, raw_days) if raw_days is not None else None,
    }
