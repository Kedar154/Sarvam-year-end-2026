"""Shared async HTTP client for Sarvam API calls."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from config import Settings, get_settings

UsageHook = Callable[[str, str, int, bool, str], None]

NON_RETRYABLE_STATUSES = {400, 401, 402, 403, 422}


class SarvamError(Exception):
    """Sanitized error from a Sarvam API call."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def sanitize_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _should_retry_status(status_code: int) -> bool:
    if status_code in NON_RETRYABLE_STATUSES:
        return False
    return status_code == 429 or status_code >= 500


def _call_usage_hook(
    usage_hook: UsageHook | None,
    product: str,
    model: str,
    ms: int,
    ok: bool,
    detail: str,
    secret: str,
) -> None:
    if usage_hook is None:
        return
    try:
        usage_hook(product, model, ms, ok, sanitize_secret(detail, secret)[:200])
    except Exception:
        pass


async def post_json(
    path: str,
    payload: dict[str, Any],
    *,
    timeout: float,
    product: str,
    model: str,
    retry: bool = True,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """POST JSON to Sarvam with api-subscription-key auth, single retry, and usage hook.

    Returns (data, None) on success or (None, sanitized_error) on failure.
    Never logs request payloads or secrets.
    """
    cfg = settings or get_settings()
    key = cfg.sarvam_api_key.strip()
    if not key:
        _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key"

    url = f"{cfg.sarvam_base_url.rstrip('/')}/{path.lstrip('/')}"
    headers = {
        "api-subscription-key": key,
        "Content-Type": "application/json",
    }
    max_attempts = 2 if retry else 1
    started = time.monotonic()

    async def _send(http: httpx.AsyncClient) -> tuple[dict[str, Any] | None, str | None]:
        last_error = "request_failed"
        for attempt in range(max_attempts):
            try:
                response = await http.post(url, json=payload, headers=headers, timeout=timeout)
            except httpx.TimeoutException:
                last_error = "timeout"
                if attempt + 1 < max_attempts:
                    continue
                break
            except httpx.TransportError as exc:
                last_error = sanitize_secret(f"transport_error: {type(exc).__name__}", key)
                if attempt + 1 < max_attempts:
                    continue
                break

            if 200 <= response.status_code < 300:
                try:
                    data = response.json()
                except ValueError:
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json"
                if not isinstance(data, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type"
                ms = int((time.monotonic() - started) * 1000)
                _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return data, None

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error

    if client is not None:
        return await _send(client)

    async with httpx.AsyncClient() as owned_client:
        return await _send(owned_client)
