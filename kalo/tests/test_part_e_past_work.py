"""Tests for sarvam.past_work (Part E)."""
from __future__ import annotations

import json

import httpx
import pytest

from config import Settings
from sarvam.past_work import (
    MAX_PAST_WORK_CHARS,
    NOT_MENTIONED_MAX_PROB,
    PAST_WORK_CRITERIA,
    PAST_WORK_LEVEL_SCORES,
    PAST_WORK_SKILLS,
    PRISM_MODEL,
    PRISM_PATH,
    PastWorkEstimate,
    estimate_past_work,
    parse_past_work_response,
)


def _live_settings() -> Settings:
    return Settings(
        sarvam_api_key="test-key-never-logged",
        sarvam_base_url="https://api.sarvam.example",
        kalo_mock=False,
        kalo_mock_prism_fail=False,
        prism_timeout=2.0,
    )


def _clear_mock_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KALO_MOCK", raising=False)
    monkeypatch.delenv("KALO_MOCK_PRISM_FAIL", raising=False)


def test_constants_and_score_cap() -> None:
    assert PRISM_PATH == "/v2/systemone"
    assert PRISM_MODEL == "sarvam-prism"
    assert MAX_PAST_WORK_CHARS == 2000
    assert NOT_MENTIONED_MAX_PROB == 0.40
    assert len(PAST_WORK_SKILLS) == 16
    assert "other" not in PAST_WORK_SKILLS
    assert all(score < 0.70 for score in PAST_WORK_LEVEL_SCORES.values())
    assert max(PAST_WORK_LEVEL_SCORES.values()) == 0.62


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_summary", ["", "   ", "\n\t  "])
async def test_empty_summary_rejected(bad_summary: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_mock_env(monkeypatch)
    res = await estimate_past_work(bad_summary, settings=_live_settings())
    assert res.ok is False
    assert res.estimates == []
    assert res.error == "Past work summary cannot be empty."


@pytest.mark.asyncio
async def test_too_long_summary_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_mock_env(monkeypatch)
    res = await estimate_past_work("a" * (MAX_PAST_WORK_CHARS + 1), settings=_live_settings())
    assert res.ok is False
    assert res.estimates == []
    assert res.error == f"Past work summary must be {MAX_PAST_WORK_CHARS} characters or fewer."


@pytest.mark.asyncio
async def test_mock_mode_returns_fixed_estimates_no_keyword_or_length_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_mock_env(monkeypatch)
    cfg = Settings(kalo_mock=True, kalo_mock_prism_fail=False)
    short_res = await estimate_past_work("hi", settings=cfg)
    long_res = await estimate_past_work(
        "Built Redis caching, Kubernetes CI/CD deployment pipelines, OAuth security, "
        "Kafka queues, regex parsers, async Python services, CSS grids, React forms, "
        "and Postgres migrations for five years. " * 5,
        settings=cfg,
    )
    expected = [
        PastWorkEstimate(skill="rest_api", level="working", result=0.45, confidence_prob=0.82),
        PastWorkEstimate(skill="sql", level="basic", result=0.25, confidence_prob=0.71),
    ]
    assert short_res.ok is True and short_res.mock is True and short_res.error is None
    assert long_res.ok is True and long_res.mock is True and long_res.error is None
    assert short_res.estimates == expected
    assert long_res.estimates == expected


@pytest.mark.asyncio
async def test_mock_prism_fail_returns_failure_no_estimates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_mock_env(monkeypatch)
    cfg = Settings(kalo_mock=True, kalo_mock_prism_fail=True)
    res = await estimate_past_work("Built REST APIs with SQL databases.", settings=cfg)
    assert res.ok is False
    assert res.estimates == []
    assert res.mock is True
    assert res.error == "Prism is unavailable. Nothing was saved."

    monkeypatch.setenv("KALO_MOCK_PRISM_FAIL", "1")
    res_env = await estimate_past_work("Built REST APIs.", settings=Settings(kalo_mock=False))
    assert res_env.ok is False
    assert res_env.estimates == []
    assert res_env.mock is False


def test_parse_past_work_response_filters_sorts_and_caps() -> None:
    data = {
        "answers": {
            "sql": {
                "choice": "experienced",
                "probabilities": {"not_mentioned": 0.10, "experienced": 0.80, "working": 0.10},
            },
            "caching": {
                "choice": "working",
                "probabilities": {"not_mentioned": 0.40, "working": 0.55, "basic": 0.05},
            },
            "testing": {
                "choice": "basic",
                "probabilities": {"not_mentioned": 0.05, "basic": 0.90},
            },
            # Dropped: not_mentioned > 0.40
            "queues": {
                "choice": "working",
                "probabilities": {"not_mentioned": 0.41, "working": 0.59},
            },
            # Dropped: choice is not_mentioned
            "css_layout": {
                "choice": "not_mentioned",
                "probabilities": {"not_mentioned": 0.10, "basic": 0.90},
            },
            # Dropped: unknown skill ignored (not in PAST_WORK_SKILLS)
            "other": {
                "choice": "experienced",
                "probabilities": {"not_mentioned": 0.0, "experienced": 1.0},
            },
            # Dropped: missing not_mentioned defaults to 1.0
            "debugging": {
                "choice": "experienced",
                "probabilities": {"experienced": 0.99},
            },
            # Dropped: malformed item
            "rest_api": "not-a-dict",
            # Dropped: unknown choice level
            "system_design": {
                "choice": "expert",
                "probabilities": {"not_mentioned": 0.0},
            },
            # Dropped: non-numeric not_mentioned probability
            "error_handling": {
                "choice": "basic",
                "probabilities": {"not_mentioned": "low"},
            },
        }
    }

    parsed = parse_past_work_response(data)
    assert parsed is not None
    assert parsed == [
        PastWorkEstimate(skill="testing", level="basic", result=0.25, confidence_prob=0.95),
        PastWorkEstimate(skill="sql", level="experienced", result=0.62, confidence_prob=0.90),
        PastWorkEstimate(skill="caching", level="working", result=0.45, confidence_prob=0.60),
    ]
    assert all(est.result <= 0.62 < 0.70 for est in parsed)


@pytest.mark.parametrize(
    "malformed",
    [
        {},
        {"answers": None},
        {"answers": ["sql"]},
        {"answers": "bad"},
    ],
)
def test_parse_past_work_response_malformed_returns_none(malformed: dict) -> None:
    assert parse_past_work_response(malformed) is None


@pytest.mark.asyncio
async def test_live_call_payload_and_usage_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_mock_env(monkeypatch)
    seen_payloads: list[dict] = []
    seen_urls: list[str] = []
    usage_events: list[tuple[str, str, int, bool, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "answers": {
                    "rest_api": {
                        "choice": "experienced",
                        "probabilities": {"not_mentioned": 0.08, "experienced": 0.85},
                    },
                    "caching": {
                        "choice": "basic",
                        "probabilities": {"not_mentioned": 0.55, "basic": 0.45},
                    },
                }
            },
        )

    def hook(product: str, model: str, ms: int, ok: bool, detail: str) -> None:
        usage_events.append((product, model, ms, ok, detail))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await estimate_past_work(
            "Built REST APIs serving 10k req/s and briefly tried caching.",
            settings=_live_settings(),
            client=client,
            usage_hook=hook,
        )

    assert res.ok is True
    assert res.mock is False
    assert res.error is None
    assert res.estimates == [
        PastWorkEstimate(skill="rest_api", level="experienced", result=0.62, confidence_prob=0.92),
    ]
    assert seen_urls == ["https://api.sarvam.example/v2/systemone"]
    assert len(seen_payloads) == 1
    payload = seen_payloads[0]
    assert payload["model"] == "sarvam-prism"
    assert payload["state"] == {
        "past_work_summary": "Built REST APIs serving 10k req/s and briefly tried caching."
    }
    assert set(payload["questions"].keys()) == set(PAST_WORK_SKILLS)
    assert len(payload["questions"]) == 16
    for q in payload["questions"].values():
        assert q["type"] == "choice"
        assert q["criteria"] == PAST_WORK_CRITERIA

    assert len(usage_events) == 1
    product, model, ms, ok, detail = usage_events[0]
    assert product == "prism"
    assert model == "sarvam-prism"
    assert ms >= 0
    assert ok is True
    assert detail == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["timeout", "http_500", "malformed"])
async def test_live_failures_return_empty_no_keyword_fallback(
    failure_mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_mock_env(monkeypatch)
    usage_events: list[tuple[str, str, int, bool, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if failure_mode == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if failure_mode == "http_500":
            return httpx.Response(500, text="server exploded")
        return httpx.Response(200, json={"unexpected": "shape"})

    def hook(product: str, model: str, ms: int, ok: bool, detail: str) -> None:
        usage_events.append((product, model, ms, ok, detail))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await estimate_past_work(
            "Built Redis caching, SQL databases, REST APIs, pytest tests, and async workers.",
            settings=_live_settings(),
            client=client,
            usage_hook=hook,
        )

    assert res.ok is False
    assert res.estimates == []
    assert res.mock is False
    assert res.error
    assert "test-key-never-logged" not in (res.error or "")
    assert len(usage_events) == 1
    assert usage_events[0][0] == "prism"
    assert usage_events[0][1] == "sarvam-prism"
    if failure_mode in {"timeout", "http_500"}:
        assert usage_events[0][3] is False


def test_part_e_engine_past_work_weak_evidence_and_api(tmp_path) -> None:
    from fastapi.testclient import TestClient
    import app as app_module
    from config import Settings
    from engine.skills import Evidence, assess

    # Engine guarantees: confidence < 0.40, times_done == 0, days_since is None, score < 70 even if result=1.0
    ev = [Evidence("past_work", 1.0, 0)]
    metrics = assess(ev)
    assert metrics["confidence"] < 0.40
    assert metrics["times_done"] == 0
    assert metrics["days_since"] is None
    assert metrics["score"] < 70.0

    # API: Prism failure saves 0 rows and returns 503
    cfg_fail = Settings(
        sarvam_api_key="",
        runner="demo",
        kalo_db=str(tmp_path / "pw_fail.db"),
        kalo_mock=True,
        kalo_mock_prism_fail=True,
    )
    app_fail = app_module.create_app(cfg_fail)
    with TestClient(app_fail) as client:
        r_fail = client.post("/profile/past-work/estimate", json={"summary": "Built FastAPI services and SQL reports."})
        assert r_fail.status_code == 503
        uid = client.cookies.get("kalo_uid")
        assert app_fail.state.store.get_evidence_rows(uid) == []

    # API: estimate -> edit/remove -> save keeps confidence < 0.40, times_done == 0, score < 70 even after re-save
    cfg_ok = Settings(
        sarvam_api_key="",
        runner="demo",
        kalo_db=str(tmp_path / "pw_ok.db"),
        kalo_mock=True,
    )
    app_ok = app_module.create_app(cfg_ok)
    with TestClient(app_ok) as client:
        too_long = client.post("/profile/past-work/estimate", json={"summary": "x" * 2001})
        assert too_long.status_code == 400

        r_est = client.post("/profile/past-work/estimate", json={"summary": "Worked on REST APIs and SQL."})
        assert r_est.status_code == 200
        estimates = r_est.json()["estimates"]
        assert len(estimates) == 2

        # User removes second estimate and raises first to "experienced"
        r_save = client.post(
            "/profile/past-work/save",
            json={"estimates": [{"skill": estimates[0]["skill"], "level": "experienced"}]},
        )
        assert r_save.status_code == 200
        by_skill = {s["skill"]: s for s in r_save.json()["skills"]}
        kept = by_skill[estimates[0]["skill"]]
        removed = by_skill[estimates[1]["skill"]]
        assert kept["confidence"] < 0.40
        assert kept["times_done"] == 0
        assert kept["score"] < 70.0
        assert removed["has_evidence"] is False

        # Re-saving same skill replaces instead of stacking confidence >= 0.40
        r_save2 = client.post(
            "/profile/past-work/save",
            json={"estimates": [{"skill": estimates[0]["skill"], "level": "experienced"}]},
        )
        assert r_save2.status_code == 200
        kept2 = {s["skill"]: s for s in r_save2.json()["skills"]}[estimates[0]["skill"]]
        assert kept2["confidence"] == kept["confidence"]
        assert kept2["confidence"] < 0.40
        assert kept2["times_done"] == 0
