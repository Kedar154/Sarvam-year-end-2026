"""Shared async HTTP client for Sarvam API calls."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import inspect
import json
from contextvars import ContextVar
from contextlib import asynccontextmanager
import os
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from config import Settings, get_settings

UsageHook = Callable[[str, str, int, bool, str], None | Awaitable[None]]

NON_RETRYABLE_STATUSES = {400, 401, 402, 403, 422}
_TRUE_VALUES = {"1", "true", "yes", "on"}


http_client_context = ContextVar("kalo_http_client", default=None)

@asynccontextmanager
async def shared_http_client():
    async with httpx.AsyncClient(follow_redirects=False) as client:
        token = http_client_context.set(client)
        try:
            yield client
        finally:
            http_client_context.reset(token)

async def public_download_target(url: str):
    if not is_safe_http_url(url):
        return None
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return None
    try:
        addresses = await asyncio.get_running_loop().getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        ips = [address[4][0] for address in addresses]
        if not ips or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast or ipaddress.ip_address(ip).is_reserved for ip in ips):
            return None
        original = httpx.URL(url)
        target = original.copy_with(host=ips[0])
        host = original.netloc.decode("ascii")
        return target, host, original.raw_host.decode("ascii")
    except (OSError, ValueError):
        return None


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
    if parsed.username or parsed.password:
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

async def _call_usage_hook(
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
        result = usage_hook(product, model, ms, ok, sanitize_secret(detail, secret)[:200])
        if inspect.isawaitable(result):
            await result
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
        await _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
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
                    await _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json", response.status_code, ""
                if not isinstance(data, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    await _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type", response.status_code, ""
                ms = int((time.monotonic() - started) * 1000)
                await _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return data, None, response.status_code, ""

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            last_body = sanitize_secret(response.text[:400], key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        await _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error, last_status, last_body

    client = client or http_client_context.get()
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
        await _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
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
                    await _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json"
                if not isinstance(parsed, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    await _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type"
                ms = int((time.monotonic() - started) * 1000)
                await _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return parsed, None

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        await _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error

    client = client or http_client_context.get()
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
        await _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key"

    url = _resolve_url(cfg.sarvam_base_url, path_or_url)
    if not is_safe_http_url(url):
        await _call_usage_hook(usage_hook, product, model, 0, False, "unsafe_url", key)
        return None, "unsafe_url"

    if not include_auth:
        raw, error = await get_bytes(
            url, timeout=timeout, product=product, model=model, retry=retry,
            settings=cfg, client=client, usage_hook=usage_hook,
        )
        if raw is None:
            return None, error
        try:
            parsed = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None, "invalid_json"
        if not isinstance(parsed, dict):
            return None, "unexpected_json_type"
        return parsed, None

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
                    await _call_usage_hook(usage_hook, product, model, ms, False, "invalid_json", key)
                    return None, "invalid_json"
                if not isinstance(parsed, dict):
                    ms = int((time.monotonic() - started) * 1000)
                    await _call_usage_hook(usage_hook, product, model, ms, False, "unexpected_json_type", key)
                    return None, "unexpected_json_type"
                ms = int((time.monotonic() - started) * 1000)
                await _call_usage_hook(usage_hook, product, model, ms, True, "ok", key)
                return parsed, None

            last_error = sanitize_secret(f"http_{response.status_code}", key)
            if _should_retry_status(response.status_code) and attempt + 1 < max_attempts:
                await _wait_before_retry(response)
                continue
            break

        ms = int((time.monotonic() - started) * 1000)
        await _call_usage_hook(usage_hook, product, model, ms, False, last_error, key)
        return None, last_error

    client = client or http_client_context.get()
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
    max_bytes: int = 25 * 1024 * 1024,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> tuple[bytes | None, str | None]:
    cfg = settings or get_settings()
    key = cfg.sarvam_api_key.strip()
    started = time.monotonic()
    if include_auth and not key:
        await _call_usage_hook(usage_hook, product, model, 0, False, "missing_api_key", "")
        return None, "missing_api_key"

    async def fetch(http):
        address = url
        headers = {"Accept-Encoding": "identity"}
        if include_auth:
            headers["api-subscription-key"] = key
        for hop in range(4):
            target = await public_download_target(address)
            if target is None:
                return None, "unsafe_url"
            request_headers = {**headers, "Host": target[1]}
            for attempt in range(2 if retry else 1):
                try:
                    async with http.stream("GET", target[0], headers=request_headers, timeout=timeout,
                                           follow_redirects=False, extensions={"sni_hostname": target[2]}) as response:
                        if response.is_redirect and response.headers.get("location"):
                            address = str(httpx.URL(address).join(response.headers["location"]))
                            headers.pop("api-subscription-key", None)
                            break
                        if 200 <= response.status_code < 300:
                            if response.headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
                                return None, "unsupported_encoding"
                            chunks = []
                            size = 0
                            async for chunk in response.aiter_bytes(chunk_size=65536):
                                size += len(chunk)
                                if size > max_bytes:
                                    return None, "download_too_large"
                                chunks.append(chunk)
                            return b"".join(chunks), None
                        error = f"http_{response.status_code}"
                        if _should_retry_status(response.status_code) and attempt == 0 and retry:
                            await _wait_before_retry(response)
                            continue
                        return None, error
                except httpx.TimeoutException:
                    error = "timeout"
                except httpx.TransportError as exc:
                    error = f"transport_error: {type(exc).__name__}"
                if attempt + 1 >= (2 if retry else 1):
                    return None, error
        return None, "too_many_redirects"

    if client is not None:
        body, error = await fetch(client)
    else:
        async with httpx.AsyncClient(limits=httpx.Limits(max_keepalive_connections=0)) as owned:
            body, error = await fetch(owned)
    await _call_usage_hook(usage_hook, product, model, int((time.monotonic() - started) * 1000), error is None, error or "ok", key)
    return body, error
