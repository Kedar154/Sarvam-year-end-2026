from itertools import product
from engine.rules import Task, decide
from engine.skills import Evidence, assess


def ev(*results, age=0):
    return [Evidence("self_rating", .5, age)] + [Evidence("explain", r, age) for r in results]


def test_no_risky_or_urgent_task_is_handed_back():
    for o, risk, h, tag, keep, s, c, d, sk, an in product(
        [0, 1], [0, 1], [None, 0, 3.9, 4, 47, 48, 500], [.1, .69, .7, 1], [0, 1],
        [0, 39, 40, 69, 70, 100], [0, .39, .4, 1], [None, 0, 28, 29], [0, 1], [0, 1]):
        out, rule = decide(Task(bool(o), bool(risk), h, tag, bool(keep), s, c, d, bool(sk), bool(an)))
        assert out in {"direct", "assist", "lead", "ask_skill", "ask_level"} and rule
        if o or risk or h is None or h < 4:
            assert out == "direct"


def test_same_task_two_deadlines():
    base = dict(score=25, confidence=.5)
    assert decide(Task(hours_left=1, **base))[0] == "direct"
    assert decide(Task(hours_left=144, **base))[0] == "lead"


def test_strong_skill_comes_back_when_rusty():
    base = dict(hours_left=100, score=85, confidence=.6)
    assert decide(Task(days_since=5, **base))[0] == "direct"
    assert decide(Task(days_since=40, **base))[0] == "assist"


def test_question_is_asked_once():
    assert decide(Task(hours_left=100, score=20, confidence=.2))[0] == "ask_level"
    assert decide(Task(hours_left=100, score=20, confidence=.2, answered_question=True))[0] == "lead"
    assert decide(Task(hours_left=100, score=20, confidence=.2, skipped_question=True))[0] == "direct"


def test_confidence_starts_low_rises_with_agreement_and_fades():
    start, four, eight = assess(ev()), assess(ev(.6, .55, .6, .65)), assess(ev(.6, .55, .6, .65, .6, .6, .65, .6))
    assert start["confidence"] == .2
    assert start["confidence"] < four["confidence"] < eight["confidence"]
    assert assess(ev(.6, .55, .6, .65, .6, .6, .65, .6, age=60))["confidence"] < eight["confidence"]


def test_surprise_lowers_confidence():
    assert assess(ev(.6, .55, .6, .65, 0))["confidence"] < assess(ev(.6, .55, .6, .65))["confidence"]


def test_ai_code_never_counts_and_hints_cost():
    base = ev(.6)
    assert assess(base + [Evidence("ai_wrote", 1, 0)]) == assess(base)
    assert Evidence("design", 1, 0, hints=2).value == .5
