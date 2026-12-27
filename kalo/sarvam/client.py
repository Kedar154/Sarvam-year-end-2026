"""Shared async HTTP client for Sarvam API calls."""
from __future__ import annotations

import asyncio
import os
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from config import Settings, get_settings

UsageHook = Callable[[str, str, int, bool, str], None]

NON_RETRYABLE_STATUSES = {400, 401, 402, 403, 422}
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
MAX_REDIRECTS = 3
_TRUE_VALUES = {"1", "true", "yes", "on"}


class SarvamError(Exception):
    """Sanitized error from a Sarvam API call."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def sanitize_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def is_mock(cfg: Settings | None = None) -> bool:
    if cfg is not None:
        return bool(getattr(cfg, "kalo_mock", False))
    return os.getenv("KALO_MOCK", "").strip().lower() in _TRUE_VALUES


def is_mock_prism_fail(cfg: Settings | None = None) -> bool:
    if cfg is not None:
        return bool(getattr(cfg, "kalo_mock_prism_fail", False))
    return os.getenv("KALO_MOCK_PRISM_FAIL", "").strip().lower() in _TRUE_VALUES


def is_safe_http_url(url: str, *, resolve_dns: bool = False) -> bool:
    import ipaddress
    import socket

    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in {"https", "http"} or not host:
        return False
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)
    except ValueError:
        if not resolve_dns:
            return True
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        except OSError:
            return False
        for info in infos:
            try:
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    return False
            except ValueError:
                return False
        return True


def _should_retry_status(status_code: int) -> bool:
    if status_code in NON_RETRYABLE_STATUSES:
        return False
    return status_code == 429 or status_code >= 500


async def _wait_before_retry(response: httpx.Response) -> None:
    """Give a busy server a moment. Honours a short Retry-After, and never waits over 3 seconds."""
    try:
        wait = float(response.headers.get("retry-after", ""))
    except ValueError:
        wait = 0.4
    if not 0 <= wait <= 3:
        wait = 3.0
    await asyncio.sleep(wait + random.uniform(0, 0.2))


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


def _resolve_url(base_url: str, path_or_url: str) -> str:
    if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
        return path_or_url
    return f"{base_url.rstrip('/')}/{path_or_url.lstrip('/')}"


async def post_json_detailed(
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
) -> tuple[dict[str, Any] | None, str | None, int | None, str]:
    """POST JSON and return (data, error, status_code, sanitized_error_body)."""
    cfg = settings or get_settings()
    key = cfg.sarvam_api_key.strip()
    if not key:
        _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key", None, ""

    url = _resolve_url(cfg.sarvam_base_url, path)
    headers = {
        "api-subscription-key": key,
        "Content-Type": "application/json",
    }
    max_attempts = 2 if retry else 1
    started = time.monotonic()

    async def _send(http: httpx.AsyncClient) -> tuple[dict[str, Any] | None, str | None, int | None, str]:
        last_error = "request_failed"
        last_status: int | None = None
        last_body = ""
        for attempt in range(max_attempts):
            try:
                response = await http.post(url, json=payload, headers=headers, timeout=timeout)
            except httpx.TimeoutException:
                last_error = "timeout"
                last_status = None
                last_body = ""
                if attempt + 1 < max_attempts:
                    continue
                break
            except httpx.TransportError as exc:
                last_error = sanitize_secret(f"transport_error: {type(exc).__name__}", key)
                last_status = None
                last_body = ""
                if attempt + 1 < max_attempts:
                    continue
                break

            last_status = response.status_code
            if 200 <= response.status_code < 300:
                try:
                    data = response.json()
                except ValueError:
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json", response.status_code, ""
                if not isinstance(data, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type", response.status_code, ""
                ms = int((time.monotonic() - started) * 1000)
                _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return data, None, response.status_code, ""

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            last_body = sanitize_secret(response.text[:400], key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error, last_status, last_body

    if client is not None:
        return await _send(client)

    async with httpx.AsyncClient() as owned_client:
        return await _send(owned_client)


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
    data, err, _status, _body = await post_json_detailed(
        path,
        payload,
        timeout=timeout,
        product=product,
        model=model,
        retry=retry,
        settings=settings,
        client=client,
        usage_hook=usage_hook,
    )
    return data, err


async def post_multipart(
    path: str,
    *,
    files: dict[str, tuple[str, bytes, str]],
    data: dict[str, str] | None = None,
    timeout: float,
    product: str,
    model: str,
    retry: bool = True,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """POST multipart/form-data to Sarvam with api-subscription-key auth.

    Set retry=False for non-idempotent job creation (such as Document AI parse).
    Never logs payloads, uploaded bytes, or secrets.
    """
    cfg = settings or get_settings()
    key = cfg.sarvam_api_key.strip()
    if not key:
        _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key"

    url = _resolve_url(cfg.sarvam_base_url, path)
    headers = {"api-subscription-key": key}
    max_attempts = 2 if retry else 1
    started = time.monotonic()

    async def _send(http: httpx.AsyncClient) -> tuple[dict[str, Any] | None, str | None]:
        last_error = "request_failed"
        for attempt in range(max_attempts):
            try:
                response = await http.post(url, files=files, data=data or {}, headers=headers, timeout=timeout)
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
                    parsed = response.json()
                except ValueError:
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json"
                if not isinstance(parsed, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type"
                ms = int((time.monotonic() - started) * 1000)
                _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return parsed, None

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error

    if client is not None:
        return await _send(client)

    async with httpx.AsyncClient() as owned_client:
        return await _send(owned_client)


async def get_json(
    path_or_url: str,
    *,
    timeout: float,
    product: str,
    model: str,
    retry: bool = True,
    include_auth: bool = True,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """GET JSON with optional api-subscription-key header, single retry, and usage hook."""
    cfg = settings or get_settings()
    key = cfg.sarvam_api_key.strip()
    if include_auth and not key:
        _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key"

    url = _resolve_url(cfg.sarvam_base_url, path_or_url)
    if not is_safe_http_url(url):
        _call_usage_hook(usage_hook, product, model, 0, False, "unsafe_url", key)
        return None, "unsafe_url"

    headers = {"api-subscription-key": key} if include_auth else {}
    max_attempts = 2 if retry else 1
    started = time.monotonic()

    async def _send(http: httpx.AsyncClient) -> tuple[dict[str, Any] | None, str | None]:
        last_error = "request_failed"
        for attempt in range(max_attempts):
            try:
                response = await http.get(url, headers=headers, timeout=timeout)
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
                    parsed = response.json()
                except ValueError:
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json"
                if not isinstance(parsed, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type"
                ms = int((time.monotonic() - started) * 1000)
                _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return parsed, None

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error

    if client is not None:
        return await _send(client)

    async with httpx.AsyncClient() as owned_client:
        return await _send(owned_client)


async def get_bytes(
    url: str,
    *,
    timeout: float,
    product: str,
    model: str,
    retry: bool = True,
    include_auth: bool = False,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> tuple[bytes | None, str | None]:
    """GET raw bytes from a validated http(s) URL.

    Defaults to include_auth=False so Sarvam API keys are never sent to pre-signed URLs.
    Stops as soon as the body passes max_bytes, and checks the address of every redirect.
    """
    cfg = settings or get_settings()
    key = cfg.sarvam_api_key.strip()
    if include_auth and not key:
        _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key"

    async def _is_safe(address: str) -> bool:
        # The download address comes from a response, so also check where its name points.
        # An injected client brings its own transport, where a DNS lookup says nothing.
        return await asyncio.to_thread(is_safe_http_url, address, resolve_dns=client is None)

    if not await _is_safe(url):
        _call_usage_hook(usage_hook, product, model, 0, False, "unsafe_url", key)
        return None, "unsafe_url"

    headers = {"api-subscription-key": key} if include_auth else {}
    max_attempts = 2 if retry else 1
    started = time.monotonic()

    async def _fetch(http: httpx.AsyncClient) -> tuple[httpx.Response, bytes, str | None]:
        address = url
        send_headers = headers
        for _hop in range(MAX_REDIRECTS + 1):
            async with http.stream("GET", address, headers=send_headers, timeout=timeout) as response:
                location = response.headers.get("location")
                if response.is_redirect and location:
                    address = str(response.url.join(location))
                    send_headers = {}  # never forward the API key to another address
                    if not await _is_safe(address):
                        return response, b"", "unsafe_url"
                    continue
                body = bytearray()
                if 200 <= response.status_code < 300:
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            return response, b"", "download_too_large"
                return response, bytes(body), None
        return response, b"", "too_many_redirects"

    async def _send(http: httpx.AsyncClient) -> tuple[bytes | None, str | None]:
        last_error = "request_failed"
        for attempt in range(max_attempts):
            try:
                response, body, refused = await _fetch(http)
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

            if refused:
                last_error = refused
                break

            if 200 <= response.status_code < 300:
                ms = int((time.monotonic() - started) * 1000)
                _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return body, None

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error

    if client is not None:
        return await _send(client)

    async with httpx.AsyncClient() as owned_client:
        return await _send(owned_client)
