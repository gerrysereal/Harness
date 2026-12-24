import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode, urljoin

import httpx

from app.config import get_settings
from app.files.context import wrap_untrusted_data
from app.security.public_http import (
    IPResolver,
    PublicOnlyTransport,
)
from app.security.public_http import SSRFBlockedError as SSRFBlockedError
from app.security.public_http import validate_public_url as validate_public_url

WEB_FETCH_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "web_fetch",
        "description": "Fetch plain text from a public HTTP(S) URL.",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
}

WEB_SEARCH_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Search the public web and return short snippets.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        _ = attrs
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data.strip():
            self.parts.append(data.strip())


def html_to_text(raw: str) -> str:
    parser = _TextExtractor()
    parser.feed(raw)
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


async def ssrf_safe_get(
    url: str,
    *,
    max_bytes: int | None = None,
    timeout_sec: float | None = None,
    max_redirects: int = 3,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: IPResolver | None = None,
) -> tuple[str, str, str]:
    settings = get_settings()
    cap_bytes = max_bytes or settings.web_fetch_max_bytes
    cap_time = timeout_sec or settings.web_fetch_timeout_sec
    current_url = await validate_public_url(url, resolver=resolver)

    timeout = httpx.Timeout(cap_time)
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        transport=transport or PublicOnlyTransport(resolver=resolver),
        trust_env=False,
        headers={"User-Agent": "HarnessBot/0.1"},
    ) as client:
        for _ in range(max_redirects + 1):
            async with client.stream("GET", current_url) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("location")
                    if not loc:
                        raise SSRFBlockedError("Redirect missing Location header")
                    next_url = urljoin(current_url, loc)
                    current_url = await validate_public_url(next_url, resolver=resolver)
                    continue
                if resp.status_code >= 400:
                    raise ValueError(f"Upstream HTTP {resp.status_code}")
                content_type = resp.headers.get("content-type", "text/plain")
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > cap_bytes:
                        raise ValueError("Response exceeds maximum allowed size")
                return current_url, content_type, buf.decode("utf-8", errors="replace")
    raise ValueError("Too many redirects")


async def run_web_fetch(
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: IPResolver | None = None,
) -> str:
    final_url, content_type, body = await ssrf_safe_get(url, transport=transport, resolver=resolver)
    text = html_to_text(body) if "html" in content_type.lower() else body.strip()
    return wrap_untrusted_data(f"web_fetch:{final_url}", text[:4000])


async def run_web_search(
    query: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: IPResolver | None = None,
) -> str:
    term = query.strip()
    if not term:
        return "Empty search query."
    base = get_settings().web_search_url
    search_url = f"{base}?{urlencode({'q': term})}"
    _, _, body = await ssrf_safe_get(search_url, transport=transport, resolver=resolver)
    text = html_to_text(body)[:3000]
    return wrap_untrusted_data(f"web_search:{term}", text or "No results.")
