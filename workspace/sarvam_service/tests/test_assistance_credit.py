import asyncio

import pytest

from lead_pipeline import initialize_lead, lead_prompt, public_lead, respond
from test_lead_pipeline import Provider, TASK


def make_flow(*, known=False, mode="teaching_mode"):
    flow = {"task": TASK, "mode": mode, "stage": "design_question"}
    profile = {
        skill: {"independent_successes": 2}
        for skill in ("validation", "streaming", "duplicate_handling")
    } if known else {}
    asyncio.run(initialize_lead(flow, Provider(), profile, []))
    return flow


@pytest.mark.parametrize("custom_answer", [False, True])
def test_visible_explanation_counts_as_assisted_without_support_flag(custom_answer):
    flow = make_flow()
    # Reproduce a restored record whose assistance flag is missing even though
    # the public question includes an explanation and worked example.
    flow["lead"]["assisted"] = {}
    assert public_lead(flow["lead"])["question"]["explanation"]
    asyncio.run(respond(flow, Provider(), "Validate before writing", option_id=None if custom_answer else "A"))
    evidence = flow["lead"]["contributions"]["validation"]
    assert evidence["outcome"] == "learning_exposure"
    assert evidence["support"] == "learning_exposure"


def test_presented_explanation_remains_assisted_if_skill_becomes_known():
    flow = make_flow()
    flow["lead"]["assisted"] = {}
    lead_prompt(flow)
    flow["lead"]["known_skills"]["validation"] = True
    assert public_lead(flow["lead"])["question"]["explanation"]
    asyncio.run(respond(flow, Provider(), "A", option_id="A"))
    assert flow["lead"]["contributions"]["validation"]["outcome"] == "learning_exposure"


def test_fresh_question_without_support_can_earn_independent_credit():
    flow = make_flow(known=True)
    question = public_lead(flow["lead"])["question"]
    assert question["explanation"] == question["example"] == ""
    assert "without adding hints" in lead_prompt(flow)
    asyncio.run(respond(flow, Provider(), "A", option_id="A"))
    evidence = flow["lead"]["contributions"]["validation"]
    assert evidence["outcome"] == "independent_success"
    assert evidence["support"] == "verification"


@pytest.mark.parametrize("action", ["wrong_answer", "clarification"])
def test_retry_question_uuid_does_not_restore_independent_credit(action):
    flow = make_flow(known=True)
    original_id = flow["lead"]["question_id"]
    if action == "wrong_answer":
        asyncio.run(respond(flow, Provider(), "B", option_id="B"))
    else:
        asyncio.run(respond(flow, Provider(), "Please explain", action="clarification"))
    assert flow["lead"]["question_id"] != original_id
    assert bool(public_lead(flow["lead"])["question"]["explanation"]) == (action == "clarification")
    asyncio.run(respond(flow, Provider(), "A", option_id="A"))
    expected = "learning_exposure" if action == "clarification" else "assisted_success"
    assert flow["lead"]["contributions"]["validation"]["outcome"] == expected


def test_partial_assist_plan_cannot_earn_independent_credit_with_missing_flag():
    flow = make_flow(known=True, mode="partial_assist")
    flow["lead"]["assisted"] = {}
    assert public_lead(flow["lead"])["proposed_plan"]
    asyncio.run(respond(flow, Provider(), "A", option_id="A"))
    assert flow["lead"]["contributions"]["validation"]["outcome"] == "assisted_success"
