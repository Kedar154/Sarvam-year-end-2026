"""Picks the mode. Pure function, no AI calls. First matching rule wins."""
from dataclasses import dataclass

RUSTY_AFTER_DAYS = 28


@dataclass(frozen=True)
class Task:
    just_do_it: bool = False
    high_risk: bool = False
    hours_left: float | None = None   # None = unknown, treated as urgent
    tag_probability: float = 1.0      # 1.0 once the user confirms the skill
    keep: bool = True
    score: float = 0.0
    confidence: float = 0.0
    days_since: float | None = None
    skipped_question: bool = False
    answered_question: bool = False
    risk_unknown: bool = False        # the risk check could not run


def decide(t: Task) -> tuple[str, str]:
    """Returns (outcome, rule). Outcome: direct, assist, lead, ask_skill, ask_level."""
    if t.just_do_it:
        return "direct", "override"
    if t.high_risk:
        return "direct", "high_risk"          # caller must add review and user approval
    if t.hours_left is None or t.hours_left < 4:
        return "direct", "urgent"
    if t.skipped_question:
        return "direct", "skipped_question"
    if t.tag_probability < 0.70:
        return "ask_skill", "unsure_skill"
    if not t.keep:
        return "direct", "not_kept"
    if t.confidence < 0.40 and not t.answered_question:
        return "ask_level", "low_confidence"
    rusty = t.days_since is not None and t.days_since > RUSTY_AFTER_DAYS
    if t.score >= 70 and not rusty:
        return "direct", "strong"
    if t.risk_unknown:
        return "direct", "risk_unknown"       # never hand back work whose risk was not checked
    if t.score < 40 and t.hours_left >= 48:
        return "lead", "learn"
    return "assist", "practise"
