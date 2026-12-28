"""Sarvam Document AI wrapper with safe polling and hardened ZIP extraction."""
from __future__ import annotations

import asyncio
import io
import re
import stat
import time
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import quote

import httpx

from config import Settings, get_settings
from sarvam.client import UsageHook, get_bytes, get_json, is_mock, is_safe_http_url, post_multipart

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
DOC_MODEL = "doc-ai-parse"
DOC_PARSE_PATH = "/doc-ai/v1/job/parse"
TERMINAL_OK = {"completed", "partially_completed"}
TERMINAL_FAIL = {"failed", "rejected"}
THIN_CHAR_THRESHOLD = 40

_DRIVE_PREFIX_RE = re.compile(r"^[a-zA-Z]:")

MOCK_DOC_MARKDOWN = (
    "# [MOCK] Sketch Design\n\n"
    "## Components\n"
    "- Product list endpoint\n"
    "- Cache store (Redis or in-memory TTL dict)\n\n"
    "## Data flow\n"
    "Request -> cache lookup -> return hit, or query database and store on miss.\n\n"
    "## Edge case\n"
    "Invalidate the cache entry on product update so stale prices expire immediately.\n\n"
    "## Done criteria\n"
    "Add unit tests for hit, miss, update invalidation, and verify response latency.\n"
)


@dataclass(frozen=True)
class DocParseResult:
    text: str
    thin: bool = False
    ok: bool = True
    error: str | None = None
    mock: bool = False


def _is_unsafe_zip_entry(info: zipfile.ZipInfo) -> bool:
    name = info.filename
    if not name or "\x00" in name:
        return True
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX_RE.match(normalized):
        return True
    if ".." in PurePosixPath(normalized).parts:
        return True
    mode = info.external_attr >> 16
    if mode and stat.S_ISLNK(mode):
        return True
    return False


def _page_order(info: zipfile.ZipInfo) -> list[tuple[int, int, str]]:
    """Sort page_2 before page_10."""
    name = info.filename.replace("\\", "/").lower()
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", name)]


def extract_safe_markdown(zip_bytes: bytes) -> tuple[str | None, str | None]:
    """Validate ZIP entries and join every .md (or .txt) file in page order."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except (zipfile.BadZipFile, OSError, ValueError):
        return None, "invalid_zip"

    with zf:
        entries = zf.infolist()
        if len(entries) > 200:
            return None, "zip_too_large"
        total_declared = 0
        md_candidates: list[zipfile.ZipInfo] = []
        txt_candidates: list[zipfile.ZipInfo] = []

        for info in entries:
            if _is_unsafe_zip_entry(info):
                return None, "unsafe_zip_path"
            if info.file_size < 0:
                return None, "invalid_zip"
            total_declared += info.file_size
            if total_declared > MAX_UNCOMPRESSED_BYTES:
                return None, "zip_too_large"
            if info.is_dir():
                continue
            low = info.filename.replace("\\", "/").lower()
            if low.endswith(".md"):
                md_candidates.append(info)
            elif low.endswith(".txt"):
                txt_candidates.append(info)

        target_list = md_candidates or txt_candidates
        if not target_list:
            return None, "no_text_in_zip"

        target_list.sort(key=_page_order)
        parts: list[str] = []
        total_read = 0
        try:
            for chosen in target_list:
                chunks: list[bytes] = []
                with zf.open(chosen, "r") as handle:
                    while True:
                        chunk = handle.read(65536)
                        if not chunk:
                            break
                        total_read += len(chunk)
                        if total_read > MAX_UNCOMPRESSED_BYTES:
                            return None, "zip_too_large"
                        chunks.append(chunk)
                part = b"".join(chunks).decode("utf-8", errors="replace").strip()
                if part:
                    parts.append(part)
        except (zipfile.BadZipFile, RuntimeError, OSError, ValueError):
            return None, "invalid_zip"

        text = "\n\n".join(parts).strip()
        return text, None


async def parse_document(
    file_bytes: bytes,
    filename: str,
    *,
    content_type: str = "image/png",
    language: str = "en-IN",
    poll_interval: float = 2.0,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
    usage_hook: UsageHook | None = None,
) -> DocParseResult:
    cfg = settings or get_settings()

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        return DocParseResult(text="", thin=False, ok=False, error="file_too_large", mock=is_mock(cfg))
    if not file_bytes:
        return DocParseResult(text="", thin=False, ok=False, error="empty_file", mock=is_mock(cfg))

    if is_mock(cfg):
        return DocParseResult(
            text=MOCK_DOC_MARKDOWN,
            thin=False,
            ok=True,
            error=None,
            mock=True,
        )

    deadline = time.monotonic() + max(0.01, cfg.doc_timeout)
    safe_filename = filename.strip() or "sketch.png"
    files = {"file": (safe_filename, file_bytes, content_type or "image/png")}
    form_data = {"language": (language or "en-IN").strip(), "output_format": "md"}

    # Never retry job creation (non-idempotent).
    start_data, start_err = await post_multipart(
        DOC_PARSE_PATH,
        files=files,
        data=form_data,
        timeout=min(cfg.doc_timeout, 30.0),
        product="doc_ai",
        model=DOC_MODEL,
        retry=False,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )
    if start_data is None:
        return DocParseResult(text="", thin=False, ok=False, error=start_err or "doc_start_failed", mock=False)

    job_id = start_data.get("job_id")
    if not isinstance(job_id, str) or not job_id.strip():
        return DocParseResult(text="", thin=False, ok=False, error="missing_job_id", mock=False)
    job_segment = quote(job_id.strip(), safe="")

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return DocParseResult(text="", thin=False, ok=False, error="doc_job_timeout", mock=False)

        status_data, status_err = await get_json(
            f"/doc-ai/v1/job/{job_segment}/status",
            timeout=max(0.1, min(remaining, 15.0)),
            product="doc_ai",
            model=DOC_MODEL,
            retry=True,
            include_auth=True,
            settings=cfg,
            client=client,
            usage_hook=usage_hook,
        )
        if status_data is None:
            return DocParseResult(text="", thin=False, ok=False, error=status_err or "doc_status_failed", mock=False)

        raw_status = status_data.get("status")
        status = raw_status.strip().lower() if isinstance(raw_status, str) else ""
        if status in TERMINAL_OK:
            break
        if status in TERMINAL_FAIL:
            return DocParseResult(text="", thin=False, ok=False, error=f"doc_job_{status}", mock=False)

        remaining_after = deadline - time.monotonic()
        if remaining_after <= 0:
            return DocParseResult(text="", thin=False, ok=False, error="doc_job_timeout", mock=False)
        if poll_interval > 0:
            await asyncio.sleep(min(poll_interval, remaining_after))

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return DocParseResult(text="", thin=False, ok=False, error="doc_job_timeout", mock=False)

    url_data, url_err = await get_json(
        f"/doc-ai/v1/job/{job_segment}/download-url",
        timeout=max(0.1, min(remaining, 15.0)),
        product="doc_ai",
        model=DOC_MODEL,
        retry=True,
        include_auth=True,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )
    if url_data is None:
        return DocParseResult(text="", thin=False, ok=False, error=url_err or "doc_url_failed", mock=False)

    download_url = url_data.get("download_url") or url_data.get("url")
    if not isinstance(download_url, str) or not is_safe_http_url(download_url):
        return DocParseResult(text="", thin=False, ok=False, error="unsafe_download_url", mock=False)

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return DocParseResult(text="", thin=False, ok=False, error="doc_job_timeout", mock=False)

    # Never send Sarvam API key to an external pre-signed download URL.
    zip_bytes, dl_err = await get_bytes(
        download_url,
        timeout=max(0.1, min(remaining, 30.0)),
        product="doc_ai",
        model=DOC_MODEL,
        retry=True,
        include_auth=False,
        settings=cfg,
        client=client,
        usage_hook=usage_hook,
    )
    if zip_bytes is None:
        return DocParseResult(text="", thin=False, ok=False, error=dl_err or "doc_download_failed", mock=False)

    text, zip_err = await asyncio.to_thread(extract_safe_markdown, zip_bytes)
    if text is None:
        return DocParseResult(text="", thin=False, ok=False, error=zip_err or "invalid_zip", mock=False)

    return DocParseResult(
        text=text,
        thin=len(text.strip()) < THIN_CHAR_THRESHOLD,
        ok=True,
        error=None,
        mock=False,
    )
