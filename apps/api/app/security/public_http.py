"""Public-only HTTP transport with DNS pinning and preserved TLS hostname."""

import asyncio
import ipaddress
import socket
from collections.abc import Callable

import httpx


class SSRFBlockedError(ValueError):
    """Raised for URL schemes, credentials, or addresses outside the public internet."""


IPResolver = Callable[[str], list[str]]


def _default_resolve(hostname: str) -> list[str]:
    infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def _is_public_ip(raw_ip: str) -> bool:
    ip = ipaddress.ip_address(raw_ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


async def _resolve_public(url: httpx.URL, resolver: IPResolver | None = None) -> list[str]:
    if url.scheme not in ("http", "https") or not url.host:
        raise SSRFBlockedError("Only public HTTP(S) URLs are allowed")
    if url.username or url.password:
        raise SSRFBlockedError("URL credentials are not allowed")
    host = url.raw_host.decode("ascii")
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        try:
            ips = await asyncio.wait_for(
                asyncio.to_thread(resolver or _default_resolve, host), timeout=5.0
            )
        except (OSError, TimeoutError) as exc:
            raise SSRFBlockedError("Unable to resolve host") from exc
    if not ips or any(not _is_public_ip(ip) for ip in ips):
        raise SSRFBlockedError("Target IP is not publicly routable")
    return ips


async def validate_public_url(url: str, resolver: IPResolver | None = None) -> str:
    try:
        parsed = httpx.URL(url.strip())
    except httpx.InvalidURL as exc:
        raise SSRFBlockedError("Invalid URL") from exc
    await _resolve_public(parsed, resolver)
    return url.strip()


class PublicOnlyTransport(httpx.AsyncBaseTransport):
    """Pin each request to a checked IP; never let HTTPX resolve the host again.

    Pool per original authority/IP avoids reusing a TLS socket for another hostname.
    Original Host and SNI preserve virtual hosting and certificate validation.
    Environment proxies are deliberately disabled.
    """

    def __init__(
        self,
        *,
        resolver: IPResolver | None = None,
        https_only: bool = False,
        transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        self._resolver = resolver
        self._https_only = https_only
        self._factory = transport_factory or (
            lambda: httpx.AsyncHTTPTransport(
                trust_env=False, limits=httpx.Limits(max_connections=2, max_keepalive_connections=1)
            )
        )
        self._pools: dict[tuple[str, str, int | None, str], httpx.AsyncBaseTransport] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        original = request.url
        if self._https_only and original.scheme != "https":
            raise SSRFBlockedError("HTTPS is required")
        ips = await _resolve_public(original, self._resolver)
        ip = ips[0]
        key = (original.scheme, original.host, original.port, ip)
        pool = self._pools.get(key)
        if pool is None:
            pool = self._factory()
            self._pools[key] = pool
        headers = request.headers.copy()
        headers["Host"] = original.netloc.decode("ascii")
        pinned = httpx.Request(
            request.method,
            original.copy_with(host=ip),
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": original.raw_host.decode("ascii")},
        )
        return await pool.handle_async_request(pinned)

    async def aclose(self) -> None:
        for pool in self._pools.values():
            await pool.aclose()
        self._pools.clear()
