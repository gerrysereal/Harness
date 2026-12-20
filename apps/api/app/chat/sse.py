import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request

SSE_KEEPALIVE = ": keepalive\n\n"
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream_with_keepalive(
    source: AsyncIterator[str],
    request: Request,
    keepalive_sec: float = 15.0,
) -> AsyncIterator[str]:
    iterator = source.__aiter__()

    async def _next_item() -> str:
        return await iterator.__anext__()

    next_task: asyncio.Task[str] | None = None
    try:
        while True:
            if await request.is_disconnected():
                break
            if next_task is None:
                next_task = asyncio.create_task(_next_item())
            done, _ = await asyncio.wait({next_task}, timeout=keepalive_sec)
            if not done:
                if await request.is_disconnected():
                    break
                yield SSE_KEEPALIVE
                continue
            try:
                chunk = next_task.result()
            except StopAsyncIteration:
                next_task = None
                break
            next_task = None
            yield chunk
    finally:
        if next_task is not None and not next_task.done():
            next_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                await next_task
        aclose = getattr(iterator, "aclose", None)
        if callable(aclose):
            with contextlib.suppress(Exception):
                await aclose()
