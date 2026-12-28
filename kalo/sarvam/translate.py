"""Standalone Mayura translation module for Kalo."""
from __future__ import annotations

import asyncio
import inspect
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from collections.abc import Awaitable, Callable

import httpx

from config import Settings, get_settings
from sarvam.client import UsageHook, is_mock, post_json

TRANSLATE_PATH = "/translate"
TRANSLATE_MODEL = "mayura:v1"
TRANSLATE_MODE = "modern-colloquial"
MAX_TRANSLATE_CHARS = 1000
MAX_CACHE_ENTRIES = 2048
TRANSLATE_TIMEOUT = 10.0
FAILURE_RETRY_SECONDS = 60.0
IDENTIFIER_RETRY_SECONDS = 3600.0

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en-IN": "English",
    "hi-IN": "Hindi",
    "bn-IN": "Bengali",
    "gu-IN": "Gujarati",
    "kn-IN": "Kannada",
    "ml-IN": "Malayalam",
    "mr-IN": "Marathi",
    "od-IN": "Odia",
    "pa-IN": "Punjabi",
    "ta-IN": "Tamil",
    "te-IN": "Telugu",
}

_BACKTICK_RE = re.compile(r"(?<!`)`([^`\r\n]+)`(?!`)")
_FILE_NAME_RE = re.compile(
    r"(?<![\w/.-])(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\."
    r"(?:py|pyi|js|jsx|mjs|cjs|ts|tsx|mts|cts|json|toml|yaml|yml|md|html|htm|"
    r"css|scss|sass|less|sql|rs|go|java|kt|c|cc|cpp|h|hpp|cs|rb|php|sh|bash|"
    r"zsh|ps1|bat|env|ini|cfg|conf|xml|svg|png|jpg|jpeg|webp|csv|txt|lock|wasm)"
    r"(?![\w-])"
)
_URL_PATH_RE = re.compile(
    r"(?<![\w/:])/(?:[A-Za-z0-9_-]+|\{[A-Za-z0-9_]+\})(?:\.[A-Za-z0-9_-]+)*"
    r"(?:/(?:[A-Za-z0-9_-]+|\{[A-Za-z0-9_]+\})(?:\.[A-Za-z0-9_-]+)*)*"
)
_SNAKE_CASE_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
_CAMEL_OR_PASCAL_RE = re.compile(
    r"\b(?:"
    r"[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*"
    r"|[A-Z][a-z]+[A-Z][A-Za-z0-9]*"
    r"|[A-Z]{2,}[a-z]{2,}[A-Za-z0-9]*"
    r"|[A-Z][a-z]+[A-Z]{2,}"
    r")\b"
)

# First code point of each target script's Unicode block. Each block is 128 characters long.
_SCRIPT_START: dict[str, int] = {
    "hi-IN": 0x0900,
    "mr-IN": 0x0900,
    "bn-IN": 0x0980,
    "pa-IN": 0x0A00,
    "gu-IN": 0x0A80,
    "od-IN": 0x0B00,
    "ta-IN": 0x0B80,
    "te-IN": 0x0C00,
    "kn-IN": 0x0C80,
    "ml-IN": 0x0D00,
}

_CODE_MARKERS = ("def ", "class ", "function ", "import ", "return ", "=>")

_cache: OrderedDict[tuple[str, str], str] = OrderedDict()
# Recent failures as key -> (retry_at, reason, ok), so a polling page does not repeat a paid call.
_failures: OrderedDict[tuple[str, str], tuple[float, str, bool]] = OrderedDict()


@dataclass(frozen=True)
class TranslateResult:
    text: str
    source_language_code: str
    target_language_code: str
    ok: bool = True
    cached: bool = False
    fallback_reason: str | None = None
    mock: bool = False


def clear_cache() -> None:
    """Clear the in-memory Mayura translation cache."""
    _cache.clear()
    _failures.clear()


def _remember_failure(text: str, target_language_code: str, reason: str, *, ok: bool, seconds: float) -> None:
    key = (target_language_code, text)
    _failures[key] = (time.monotonic() + seconds, reason, ok)
    _failures.move_to_end(key)
    while len(_failures) > MAX_CACHE_ENTRIES:
        _failures.popitem(last=False)


def _recent_failure(text: str, target_language_code: str) -> tuple[str, bool] | None:
    key = (target_language_code, text)
    entry = _failures.get(key)
    if entry is None:
        return None
    retry_at, reason, ok = entry
    if time.monotonic() >= retry_at:
        _failures.pop(key, None)
        return None
    return reason, ok


def get_cached_translation(text: str, target_language_code: str) -> str | None:
    """Return a cached translation for (target_language_code, text), if present."""
    key = (target_language_code, text)
    value = _cache.get(key)
    if value is not None:
        _cache.move_to_end(key)
    return value


def _store_cached_translation(text: str, target_language_code: str, translated_text: str) -> None:
    key = (target_language_code, text)
    _cache[key] = translated_text
    _cache.move_to_end(key)
    while len(_cache) > MAX_CACHE_ENTRIES:
        _cache.popitem(last=False)


def extract_protected_tokens(text: str) -> list[str]:
    """Extract code spans, filenames, API paths, snake_case, and camelCase/PascalCase tokens.

    Returns unique tokens in first-seen order.
    """
    seen: set[str] = set()
    tokens: list[str] = []

    def _add(token: str) -> None:
        cleaned = token.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)

    for match in _BACKTICK_RE.finditer(text):
        _add(match.group(1))
    for pattern in (_FILE_NAME_RE, _URL_PATH_RE, _SNAKE_CASE_RE, _CAMEL_OR_PASCAL_RE):
        for match in pattern.finditer(text):
            _add(match.group(0))

    return tokens


def _token_preserved(token: str, translated: str) -> bool:
    """Return True when token appears verbatim without mutating ASCII word boundaries."""
    escaped = re.escape(token)
    prefix = (
        r"(?<![A-Za-z0-9_])"
        if token[0].isascii() and (token[0].isalnum() or token[0] == "_")
        else ""
    )
    suffix = (
        r"(?![A-Za-z0-9_])"
        if token[-1].isascii() and (token[-1].isalnum() or token[-1] == "_")
        else ""
    )
    return re.search(f"{prefix}{escaped}{suffix}", translated) is not None


def _already_in_target_script(text: str, target_language_code: str) -> bool:
    """True when most letters are already in the target script, so there is nothing to translate."""
    start = _SCRIPT_START.get(target_language_code)
    if start is None:
        return False
    native = sum(1 for ch in text if start <= ord(ch) < start + 128)
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    return native > latin


def _looks_like_code(text: str) -> bool:
    """Return True when text looks like a fenced code block or multi-marker snippet."""
    if "```" in text:
        return True
    markers = sum(1 for marker in _CODE_MARKERS if marker in text)
    if "SELECT " in text and ";" in text:
        markers += 1
    if "{" in text and "}" in text and "\n" in text:
        markers += 1
    return markers >= 2


async def translate_text(
    text: str,
    target_language_code: str,
    *,
    source_language_code: str = "en-IN",
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
    allow_call: Callable[[], bool | Awaitable[bool]] | None = None,
) -> TranslateResult:
    """Translate text with Mayura while preserving technical identifiers and failing soft.

    `allow_call` is asked only when a real Mayura call is needed, so cached text is free.
    """
    if not text or not text.strip():
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
        )

    if target_language_code == source_language_code:
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
        )

    if target_language_code not in SUPPORTED_LANGUAGES:
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=False,
            fallback_reason="unsupported_language",
        )

    if _already_in_target_script(text, target_language_code):
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
            fallback_reason="already_translated",
        )

    if _looks_like_code(text):
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
            fallback_reason="code_preserved",
        )

    if len(text) > MAX_TRANSLATE_CHARS:
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
            fallback_reason="too_long",
        )

    cached = get_cached_translation(text, target_language_code)
    if cached is not None:
        return TranslateResult(
            text=cached,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
            cached=True,
        )

    cfg = settings or get_settings()
    if is_mock(cfg):
        mock_text = f"[MOCK {target_language_code}] {text}"
        _store_cached_translation(text, target_language_code, mock_text)
        return TranslateResult(
            text=mock_text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=True,
            mock=True,
        )

    failed = _recent_failure(text, target_language_code)
    if failed is not None:
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=failed[1],
            fallback_reason=failed[0],
        )
    allowed = allow_call() if allow_call is not None else True
    if inspect.isawaitable(allowed):
        allowed = await allowed
    if not allowed:
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=False,
            fallback_reason="limit_reached",
        )

    payload = {
        "input": text,
        "source_language_code": source_language_code,
        "target_language_code": target_language_code,
        "model": TRANSLATE_MODEL,
        "mode": TRANSLATE_MODE,
    }
    data, err = await post_json(
        TRANSLATE_PATH,
        payload,
        timeout=TRANSLATE_TIMEOUT,
        product="mayura",
        model=TRANSLATE_MODEL,
        retry=True,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )
    if data is None:
        _remember_failure(
            text, target_language_code, err or "translate_failed", ok=False, seconds=FAILURE_RETRY_SECONDS
        )
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=False,
            fallback_reason=err or "translate_failed",
        )

    translated = data.get("translated_text")
    if not isinstance(translated, str) or not translated.strip():
        _remember_failure(text, target_language_code, "translate_failed", ok=False, seconds=FAILURE_RETRY_SECONDS)
        return TranslateResult(
            text=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            ok=False,
            fallback_reason=err or "translate_failed",
        )

    for token in extract_protected_tokens(text):
        if not _token_preserved(token, translated):
            _remember_failure(
                text, target_language_code, "identifier_changed", ok=True, seconds=IDENTIFIER_RETRY_SECONDS
            )
            return TranslateResult(
                text=text,
                source_language_code=source_language_code,
                target_language_code=target_language_code,
                ok=True,
                fallback_reason="identifier_changed",
            )

    _store_cached_translation(text, target_language_code, translated)
    return TranslateResult(
        text=translated,
        source_language_code=source_language_code,
        target_language_code=target_language_code,
        ok=True,
        cached=False,
        mock=False,
    )


async def translate_many(
    texts: list[str],
    target_language_code: str,
    **kwargs: Any,
) -> list[TranslateResult]:
    """Translate multiple strings concurrently while preserving order."""
    if not texts:
        return []
    tasks = [translate_text(item, target_language_code, **kwargs) for item in texts]
    return list(await asyncio.gather(*tasks))
