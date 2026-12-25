"""Skill score, familiarity and confidence. Pure functions, no AI calls."""
from dataclasses import dataclass

HALF_LIFE_DAYS = 45
WEIGHTS = {"tests_passed": 1.5, "design": 1.0, "explain": 1.0, "self_rating": 1.0, "ai_wrote": 0.0}
SELF_RATING = {1: 0.2, 2: 0.5, 3: 0.8}


@dataclass(frozen=True)
class Evidence:
    kind: str
    result: float      # 0.0 to 1.0, before hints
    age_days: float
    hints: int = 0

    @property
    def value(self) -> float:
        return max(0.0, min(1.0, self.result)) * max(0.0, 1 - 0.25 * self.hints)


def _totals(evidence):
    n = total = 0.0
    for e in evidence:
        w = WEIGHTS[e.kind] * 0.5 ** (max(0.0, e.age_days) / HALF_LIFE_DAYS)
        n += w
        total += w * e.value
    return n, total


def assess(evidence):
    """evidence is oldest first. Returns score 0-100, confidence 0-1, times_done, days_since."""
    ev = [e for e in evidence if WEIGHTS[e.kind] > 0]
    if not ev:
        return {"score": 0.0, "confidence": 0.0, "times_done": 0, "days_since": None}
    n, total = _totals(ev)
    misses = []
    for i in range(1, len(ev)):
        pn, pt = _totals(ev[:i])
        misses.append(abs(ev[i].value - pt / pn))
    recent = misses[-5:]
    agreement = 1 - sum(recent) / len(recent) if recent else 1.0
    done = [e for e in ev if e.kind != "self_rating"]
    return {
        "score": round(100 * total / n, 1),
        "confidence": round(n / (n + 4) * agreement, 3),
        "times_done": len(done),
        "days_since": min((e.age_days for e in done), default=None),
    }
