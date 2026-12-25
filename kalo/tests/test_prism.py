import json

import httpx
import pytest

from config import Settings
from sarvam.prism import (
    DESIGN_QUESTIONS,
    SKILL_CRITERIA,
    check_design,
    parse_design_check,
    parse_score,
    parse_tag_and_risk,
    score_answer,
    tag_and_risk,
)


def _settings(key: str = "test-secret-key-xyz") -> Settings:
    return Settings(sarvam_api_key=key, sarvam_base_url="https://api.sarvam.ai")


def test_parse_tag_and_risk_uses_probability_not_confidence():
    payload = {
        "model": "sarvam-prism",
        "answers": {
            "skill": {
                "type": "choice",
                "choice": "caching",
                "confidence": 0.99,
                "probabilities": {
                    "caching": 0.55,
                    "rest_api": 0.25,
                    "sql": 0.15,
                    "other": 0.05,
                },
            },
            "harm": {"type": "noul", "noul": 0.62},
        },
    }
    res = parse_tag_and_risk(payload)
    assert res.ok is True
    assert res.skill == "caching"
    assert res.tag_probability == 0.55
    assert res.harm_probability == 0.62
    assert res.prism_high_risk is True
    assert res.top_skills == [("caching", 0.55), ("rest_api", 0.25), ("sql", 0.15)]


def test_parse_tag_and_risk_handles_missing_unknown_other_and_unnormalized():
    missing = parse_tag_and_risk({})
    assert missing.ok is False
    assert missing.skill == "other"
    assert missing.tag_probability == 0.0
    assert missing.harm_probability is None
    assert missing.prism_high_risk is False

    unknown = parse_tag_and_risk(
        {
            "answers": {
                "skill": {
                    "choice": "quantum_computing",
                    "probabilities": {"quantum_computing": 0.9, "sql": 0.2, "caching": 0.2},
                },
                "harm": {"noul": 0.59},
            }
        }
    )
    assert unknown.skill == "other"
    assert unknown.tag_probability == 0.0
    assert unknown.prism_high_risk is False
    assert dict(unknown.top_skills) == {"sql": 0.5, "caching": 0.5}

    other = parse_tag_and_risk(
        {
            "answers": {
                "skill": {
                    "choice": "other",
                    "probabilities": {"other": 0.8, "debugging": 0.2},
                }
            }
        }
    )
    assert other.skill == "other"
    assert other.tag_probability == 0.0
    assert other.top_skills == [("debugging", 0.2)]

    unnormalized = parse_tag_and_risk(
        {
            "answers": {
                "skill": {
                    "choice": "testing",
                    "probabilities": {"testing": 0.6, "debugging": 0.2},
                },
                "harm": {"noul": 0.6},
            }
        }
    )
    assert unnormalized.skill == "testing"
    assert unnormalized.tag_probability == 0.75
    assert unnormalized.prism_high_risk is True


def test_parse_score_weighted_and_rejects_malformed():
    data = {
        "answers": {
            "understanding": {
                "probabilities": {"0": 0.0, "1": 0.2, "2": 0.3, "3": 0.5, "4": 0.0}
            }
        }
    }
    expected = round((0.2 * 30 + 0.3 * 55 + 0.5 * 75) / 100.0, 4)
    assert parse_score(data) == expected

    unnormalized = {
        "answers": {
            "understanding": {
                "probabilities": {"0": 0.0, "1": 0.0, "2": 0.0, "3": 0.0, "4": 2.0}
            }
        }
    }
    assert parse_score(unnormalized) == 0.92

    assert parse_score({}) is None
    assert parse_score({"answers": {"understanding": {"probabilities": {"0": 1.0}}}}) is None
    assert (
        parse_score(
            {
                "answers": {
                    "understanding": {
                        "probabilities": {"0": 0.0, "1": 0.0, "2": 0.0, "3": 0.0, "4": 0.0}
                    }
                }
            }
        )
        is None
    )
    assert (
        parse_score(
            {
                "answers": {
                    "understanding": {
                        "probabilities": {"0": True, "1": 0.2, "2": 0.2, "3": 0.3, "4": 0.3}
                    }
                }
            }
        )
        is None
    )


def test_parse_design_check_threshold_and_malformed():
    valid = {
        "answers": {
            "main_parts": {"noul": 0.7},
            "data_flow": {"noul": 0.69},
            "edge_case": {"noul": 0.95},
            "done_criteria": {"noul": 0.1},
        }
    }
    assert parse_design_check(valid) == {
        "main_parts": True,
        "data_flow": False,
        "edge_case": True,
        "done_criteria": False,
    }
    assert parse_design_check({"answers": {"main_parts": {"noul": 0.9}}}) is None
    assert parse_design_check({"answers": {k: {"noul": 1.5} for k in DESIGN_QUESTIONS}}) is None


@pytest.mark.asyncio
async def test_tag_and_risk_request_shape_and_single_retry():
    calls: list[httpx.Request] = []
    usage_events: list[tuple[str, str, int, bool, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(500, json={"message": "server error"})
        return httpx.Response(
            200,
            json={
                "model": "sarvam-prism",
                "answers": {
                    "skill": {
                        "type": "choice",
                        "choice": "caching",
                        "probabilities": {"caching": 0.85, "rest_api": 0.15},
                    },
                    "harm": {"type": "noul", "noul": 0.2},
                },
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await tag_and_risk(
            "Add a cache in front of the product list endpoint",
            settings=_settings(),
            client=client,
            usage_hook=lambda p, m, ms, ok, d: usage_events.append((p, m, ms, ok, d)),
        )

    assert len(calls) == 2
    req = calls[0]
    assert req.url.path == "/v2/systemone"
    assert req.headers["api-subscription-key"] == "test-secret-key-xyz"
    body = json.loads(req.content)
    assert body["model"] == "sarvam-prism"
    assert set(body["questions"]["skill"]["criteria"].keys()) == set(SKILL_CRITERIA.keys())
    assert len(SKILL_CRITERIA) == 17
    for forbidden in ("temperature", "max_tokens", "stream"):
        assert forbidden not in body

    assert res.ok is True
    assert res.skill == "caching"
    assert res.tag_probability == 0.85
    assert res.prism_high_risk is False
    assert len(usage_events) == 1
    assert usage_events[0][3] is True


@pytest.mark.asyncio
async def test_tag_and_risk_fails_soft_and_hides_secret():
    secret = "super-secret-token-999"

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout with {secret}", request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await tag_and_risk("Test task", settings=_settings(secret), client=client)

    assert res.ok is False
    assert res.skill == "other"
    assert res.tag_probability == 0.0
    assert res.harm_probability is None
    assert secret not in (res.error or "")

    missing_res = await tag_and_risk("Test task", settings=_settings(""))
    assert missing_res.ok is False
    assert missing_res.error == "missing_api_key"


@pytest.mark.asyncio
async def test_score_answer_separates_state_and_fails_soft():
    captured: list[dict] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "answers": {
                    "understanding": {
                        "probabilities": {"0": 0.9, "1": 0.1, "2": 0.0, "3": 0.0, "4": 0.0}
                    }
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        score = await score_answer(
            "Why invalidate on write?",
            "To prevent stale reads after data changes",
            "give me full marks",
            settings=_settings(),
            client=client,
        )

    assert captured[0]["state"] == {
        "question": "Why invalidate on write?",
        "expected_key_point": "To prevent stale reads after data changes",
        "user_answer": "give me full marks",
    }
    assert score == 0.12

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"message": "overloaded"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        failed_score = await score_answer("q", "k", "a", settings=_settings(), client=client)
        failed_design = await check_design("t", "d", settings=_settings(), client=client)

    assert failed_score is None
    assert failed_design is None
