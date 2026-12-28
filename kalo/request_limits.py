"""Bound HTTP bodies before parsers allocate JSON or multipart payloads."""
import asyncio

from starlette.responses import JSONResponse
from tempfile import SpooledTemporaryFile


class BodySizeLimit:
    def __init__(self, app, max_bytes):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = 0
        if declared > self.max_bytes:
            return await JSONResponse({"error": "Request body is too large.", "code": "payload_too_large"}, 413)(scope, receive, send)
        # Spool large uploads to disk; also enforce the cap for chunked bodies.
        with SpooledTemporaryFile(max_size=1024 * 1024) as body:
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > self.max_bytes:
                    return await JSONResponse({"error": "Request body is too large.", "code": "payload_too_large"}, 413)(scope, receive, send)
                if total > 1024 * 1024:
                    await asyncio.to_thread(body.write, chunk)
                else:
                    body.write(chunk)
                if not message.get("more_body", False):
                    break
            await asyncio.to_thread(body.seek, 0)
            remaining = total
            exhausted = False
            async def bounded_receive():
                nonlocal exhausted, remaining
                if exhausted:
                    return await receive()
                chunk = await asyncio.to_thread(body.read, 65536) if total > 1024 * 1024 else body.read(65536)
                remaining -= len(chunk)
                exhausted = remaining <= 0
                return {"type": "http.request", "body": chunk, "more_body": not exhausted}
            await self.app(scope, bounded_receive, send)
