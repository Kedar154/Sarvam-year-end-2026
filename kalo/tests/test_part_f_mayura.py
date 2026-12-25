"""Tests for the standalone Mayura translation module (Part F)."""
from __future__ import annotations

import json

import httpx
import pytest

from config import Settings
from sarvam import translate
from sarvam.translate import (
    MAX_CACHE_ENTRIES,
    MAX_TRANSLATE_CHARS,
    SUPPORTED_LANGUAGES,
    TRANSLATE_MODE,
    TRANSLATE_MODEL,
    TRANSLATE_PATH,
    clear_cache,
    extract_protected_tokens,
    get_cached_translation,
    translate_many,
    translate_text,
)


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    clear_cache()


def _live_settings() -> Settings:
    return Settings(
        sarvam_api_key="test-key-not-real",
        sarvam_base_url="https://api.sarvam.ai",
        kalo_mock=False,
    )


def _mock_settings() -> Settings:
    return Settings(
        sarvam_api_key="",
        sarvam_base_url="https://api.sarvam.ai",
        kalo_mock=True,
    )


def test_supported_languages_exact_eleven() -> None:
    assert len(SUPPORTED_LANGUAGES) == 11
    assert set(SUPPORTED_LANGUAGES.keys()) == {
        "en-IN",
        "hi-IN",
        "bn-IN",
        "gu-IN",
        "kn-IN",
        "ml-IN",
        "mr-IN",
        "od-IN",
        "pa-IN",
        "ta-IN",
        "te-IN",
    }


def test_extract_protected_tokens_deduplicates_and_preserves_order() -> None:
    text = (
        "Update `get_or_load` in ttl_cache.py and next.config.mjs "
        "(see kalo/flow.py, index.html). Call /api/products and /v2/dictate "
        "using TTLCache, DemoRunner, getProductList, hours_left, and get_or_load."
    )
    tokens = extract_protected_tokens(text)
    for expected in (
        "get_or_load",
        "ttl_cache.py",
        "next.config.mjs",
        "kalo/flow.py",
        "index.html",
        "/api/products",
        "/v2/dictate",
        "TTLCache",
        "DemoRunner",
        "getProductList",
        "hours_left",
    ):
        assert expected in tokens
    assert tokens.count("get_or_load") == 1
    assert tokens[0] == "get_or_load"


@pytest.mark.asyncio
async def test_english_target_returns_immediately_without_http_call() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"translated_text": "unexpected"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            "Check ttl_cache.py before shipping.",
            "en-IN",
            settings=_live_settings(),
            client=client,
        )

    assert not called
    assert result.ok is True
    assert result.cached is False
    assert result.mock is False
    assert result.text == "Check ttl_cache.py before shipping."


@pytest.mark.asyncio
async def test_unsupported_language_returns_original_with_error() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"translated_text": "unexpected"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            "Hello developer",
            "fr-FR",
            settings=_live_settings(),
            client=client,
        )

    assert not called
    assert result.ok is False
    assert result.fallback_reason == "unsupported_language"
    assert result.text == "Hello developer"


@pytest.mark.asyncio
async def test_mock_mode_preserves_identifiers_and_caches() -> None:
    text = "Edit ttl_cache.py and call get_or_load via /api/products."
    first = await translate_text(text, "hi-IN", settings=_mock_settings())
    assert first.ok is True
    assert first.mock is True
    assert first.cached is False
    assert first.text == f"[MOCK hi-IN] {text}"
    assert get_cached_translation(text, "hi-IN") == first.text

    for token in ("ttl_cache.py", "get_or_load", "/api/products"):
        assert token in first.text

    second = await translate_text(text, "hi-IN", settings=_mock_settings())
    assert second.ok is True
    assert second.cached is True
    assert second.text == first.text


@pytest.mark.asyncio
async def test_cache_hit_makes_only_one_http_call() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path == TRANSLATE_PATH
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == TRANSLATE_MODEL
        assert body["mode"] == TRANSLATE_MODE
        assert body["source_language_code"] == "en-IN"
        assert body["target_language_code"] == "hi-IN"
        return httpx.Response(200, json={"translated_text": "यह एक कैश किया गया उत्तर है।"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first = await translate_text(
            "This is a cached answer.",
            "hi-IN",
            settings=_live_settings(),
            client=client,
        )
        second = await translate_text(
            "This is a cached answer.",
            "hi-IN",
            settings=_live_settings(),
            client=client,
        )

    assert calls == 1
    assert first.ok is True and first.cached is False and first.mock is False
    assert second.ok is True and second.cached is True
    assert first.text == second.text == "यह एक कैश किया गया उत्तर है।"


@pytest.mark.asyncio
async def test_identifier_preservation_valid_translation_passes() -> None:
    source = "Keep ttl_cache.py, get_or_load, TTLCache, and /api/products unchanged."
    translated = "ttl_cache.py, get_or_load, TTLCache, और /api/products को बिना बदले रखें।"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"translated_text": translated})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            source,
            "hi-IN",
            settings=_live_settings(),
            client=client,
        )

    assert result.ok is True
    assert result.fallback_reason is None
    assert result.text == translated


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "mutated"),
    [
        ("Update ttl_cache.py first.", "पहले कैश.py अपडेट करें।"),
        ("Call get_or_load on cache miss.", "कैश मिस पर get_or_loads कॉल करें।"),
    ],
)
async def test_identifier_mutation_falls_back_to_english_without_caching(
    source: str,
    mutated: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"translated_text": mutated})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            source,
            "hi-IN",
            settings=_live_settings(),
            client=client,
        )

    assert result.ok is True
    assert result.fallback_reason == "identifier_changed"
    assert result.text == source
    assert get_cached_translation(source, "hi-IN") is None


@pytest.mark.asyncio
async def test_fenced_code_block_preserved_without_http_call() -> None:
    called = False
    code_text = "```python\ndef get_or_load(k):\n    return cache.get(k)\n```"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"translated_text": "bad"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            code_text,
            "hi-IN",
            settings=_live_settings(),
            client=client,
        )

    assert not called
    assert result.ok is True
    assert result.fallback_reason == "code_preserved"
    assert result.text == code_text


@pytest.mark.asyncio
async def test_http_500_returns_original_english_ok_false() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server down"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            "Explain why TTL matters.",
            "ta-IN",
            settings=_live_settings(),
            client=client,
        )

    assert result.ok is False
    assert result.text == "Explain why TTL matters."
    assert result.fallback_reason == "http_500"
    assert get_cached_translation("Explain why TTL matters.", "ta-IN") is None


@pytest.mark.asyncio
async def test_network_error_returns_original_english_ok_false() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            "Explain why TTL matters.",
            "bn-IN",
            settings=_live_settings(),
            client=client,
        )

    assert result.ok is False
    assert result.text == "Explain why TTL matters."
    assert result.fallback_reason is not None
    assert "transport_error" in result.fallback_reason


@pytest.mark.asyncio
async def test_text_over_max_chars_returns_original_without_http_call() -> None:
    called = False
    long_text = "a" * (MAX_TRANSLATE_CHARS + 1)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"translated_text": "short"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            long_text,
            "hi-IN",
            settings=_live_settings(),
            client=client,
        )

    assert not called
    assert result.ok is True
    assert result.fallback_reason == "too_long"
    assert result.text == long_text


@pytest.mark.asyncio
async def test_usage_hook_records_mayura_and_model() -> None:
    records: list[tuple[str, str, int, bool, str]] = []

    def usage_hook(product: str, model: str, ms: int, ok: bool, detail: str) -> None:
        records.append((product, model, ms, ok, detail))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"translated_text": "नमस्ते डेवलपर"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await translate_text(
            "Hello developer",
            "hi-IN",
            settings=_live_settings(),
            client=client,
            usage_hook=usage_hook,
        )

    assert result.ok is True
    assert len(records) == 1
    product, model, ms, ok, detail = records[0]
    assert product == "mayura"
    assert model == "mayura:v1"
    assert ms >= 0
    assert ok is True
    assert detail == "ok"


@pytest.mark.asyncio
async def test_translate_many_preserves_order_and_lru_eviction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_post_json(path: str, payload: dict[str, object], **kwargs: object):
        return {"translated_text": f"HI:{payload['input']}"}, None

    monkeypatch.setattr(translate, "post_json", fake_post_json)
    results = await translate_many(
        ["first", "second", "third"],
        "hi-IN",
        settings=_live_settings(),
    )
    assert [r.text for r in results] == ["HI:first", "HI:second", "HI:third"]

    # Verify cache respects MAX_CACHE_ENTRIES bound.
    for idx in range(MAX_CACHE_ENTRIES + 5):
        translate._store_cached_translation(f"item-{idx}", "hi-IN", f"val-{idx}")
    assert len(translate._cache) == MAX_CACHE_ENTRIES
    assert get_cached_translation("item-0", "hi-IN") is None
    assert get_cached_translation(f"item-{MAX_CACHE_ENTRIES + 4}", "hi-IN") == f"val-{MAX_CACHE_ENTRIES + 4}"


def test_part_f_api_language_persistence_scoring_and_option_matching(tmp_path) -> None:
    from unittest.mock import AsyncMock, patch
    from fastapi.testclient import TestClient
    import app as app_module
    from config import Settings
    from sarvam.translate import clear_cache

    clear_cache()
    cfg = Settings(
        sarvam_api_key="",
        runner="demo",
        kalo_db=str(tmp_path / "mayura_api.db"),
        kalo_mock=True,
        kalo_public=False,
    )
    app = app_module.create_app(cfg)
    with TestClient(app) as client:
        # Default language is English
        g0 = client.get("/language")
        assert g0.status_code == 200
        assert g0.json()["language"] == "en-IN"
        assert len(g0.json()["languages"]) == 11

        # Reject unsupported language
        bad = client.post("/language", json={"language": "xx-XX"})
        assert bad.status_code == 400

        # Persist Hindi per user
        s1 = client.post("/language", json={"language": "hi-IN"})
        assert s1.status_code == 200
        assert s1.json()["language"] == "hi-IN"
        assert client.get("/language").json()["language"] == "hi-IN"

        # Create Assist task -> reason translated, original English kept in SQLite
        client.post("/profile", json={"id": "beginner"})
        t = client.post("/tasks", json={"text": "Add a cache to the product list endpoint", "hours_left": 24}).json()
        assert t["language"] == "hi-IN"
        assert t["reason"].startswith("[MOCK hi-IN] ")
        assert "reason_en" in t

        started = client.post(f"/tasks/{t['id']}/start").json()
        assert started["state"] == "collecting"
        assert started["prompt"]["question"].startswith("[MOCK hi-IN] ")
        assert started["prompt"]["option_items"][0]["id"] == "opt_0"
        assert started["prompt"]["option_items"][0]["label"].startswith("[MOCK hi-IN] ")
        eng_opt = started["prompt"]["option_items"][0]["value"]
        tr_opt = started["prompt"]["option_items"][0]["label"]
        assert not eng_opt.startswith("[MOCK")

        # Scoring uses original English question, NOT translated question
        uid = client.cookies.get("kalo_uid")
        before_ev = len(app.state.store.get_evidence_rows(uid, "caching"))
        score_spy = AsyncMock(return_value=0.8)
        with patch("sarvam.prism.score_answer", new=score_spy):
            # Submit typed translated option -> treated as click with NO evidence
            r_ans = client.post(
                f"/tasks/{t['id']}/answer",
                json={"text": tr_opt, "skip": False},
            )
        assert r_ans.status_code == 200
        assert score_spy.call_count == 0
        assert len(app.state.store.get_evidence_rows(uid, "caching")) == before_ev

        # Second task: click via option_id with reason -> scores against ORIGINAL English question
        t2 = client.post("/tasks", json={"text": "Add pagination cache to product list", "hours_left": 24}).json()
        s2 = client.post(f"/tasks/{t2['id']}/start").json()
        orig_q = s2["prompt"]["question_en"]
        score_spy2 = AsyncMock(return_value=0.75)
        with patch("sarvam.prism.score_answer", new=score_spy2):
            r2 = client.post(
                f"/tasks/{t2['id']}/answer",
                json={"option_id": "opt_0", "reason": "Lower DB load and simple invalidation."},
            )
        assert r2.status_code == 200
        assert score_spy2.call_count == 1
        assert score_spy2.call_args.args[0] == orig_q
        assert not score_spy2.call_args.args[0].startswith("[MOCK hi-IN]")
