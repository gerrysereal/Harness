import asyncio
import ipaddress
import re
import socket
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse

import httpx

from app.config import get_settings
from app.files.context import wrap_untrusted_data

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


class SSRFBlockedError(ValueError):
    """Raised when a URL resolves to a disallowed scheme or non-public IP."""


IPResolver = Callable[[str], list[str]]


def _default_resolve(hostname: str) -> list[str]:
    infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    return list({str(info[4][0]) for info in infos})


def _is_public_ip(raw_ip: str) -> bool:
    ip = ipaddress.ip_address(raw_ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def validate_public_url(url: str, resolver: IPResolver | None = None) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise SSRFBlockedError("Only http and https URLs are allowed")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain"):
        raise SSRFBlockedError("Disallowed host")

    resolve_fn = resolver or _default_resolve
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        try:
            ips = await asyncio.to_thread(resolve_fn, host)
        except OSError as exc:
            raise SSRFBlockedError("Unable to resolve host") from exc

    if not ips or any(not _is_public_ip(ip) for ip in ips):
        raise SSRFBlockedError("Target IP is not publicly routable")
    return url.strip()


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
        transport=transport,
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
    final_url, content_type, body = await ssrf_safe_get(
        url, transport=transport, resolver=resolver
    )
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
