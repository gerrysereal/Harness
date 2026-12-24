"""Remote Streamable HTTP MCP client for Harness.

Connects to external MCP servers (such as AgentWorkbench mcp-hub) over HTTPS,
caches discovered tool schemas for prompt-prefix stability, compresses tool
outputs, and wraps all tool responses in untrusted-data delimiters.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.optimizer import ToolResultCache, compress_tool_output, tool_result_cache
from app.config import get_settings
from app.files.context import wrap_untrusted_data
from app.models.mcp_server import McpServer
from app.models.user import utcnow
from app.security.crypto import decrypt_secret
from app.security.guard import inspect_text
from app.security.public_http import PublicOnlyTransport
from app.tools.web import SSRFBlockedError, validate_public_url

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(value: str, limit: int = 16) -> str:
    cleaned = _SLUG_RE.sub("_", value.strip().lower()).strip("_")
    return (cleaned or "srv")[:limit]


def make_mcp_tool_name(server_name: str, tool_name: str) -> str:
    s = _slug(server_name, 14)
    t = _slug(tool_name, 42)
    return f"mcp__{s}__{t}"[:64]


def _parse_jsonrpc_body(content_type: str, text: str) -> dict[str, Any]:
    ct = content_type.lower()
    if "text/event-stream" in ct:
        last_obj: dict[str, Any] = {}
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                    last_obj = parsed
            except json.JSONDecodeError:
                continue
        return last_obj
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


async def _validate_mcp_url(url: str) -> str:
    clean = url.strip().rstrip("/")
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("MCP URL must start with http:// or https://")
    if get_settings().app_env != "development":
        if parsed.scheme != "https":
            raise SSRFBlockedError("MCP server URL must use https:// in production")
        await validate_public_url(clean)
    return clean


async def _mcp_request(
    base_url: str,
    api_key: str,
    method: str,
    params: dict[str, Any],
    *,
    actor_id: str = "",
    actor_role: str = "",
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    url = await _validate_mcp_url(base_url)
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if actor_id:
        headers["X-Actor-Id"] = actor_id
    if actor_role:
        headers["X-Role"] = actor_role

    timeout = httpx.Timeout(connect=10.0, read=timeout_sec, write=15.0, pool=15.0)
    public_only = get_settings().app_env != "development"
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=not public_only,
        transport=PublicOnlyTransport(https_only=True) if public_only else None,
    ) as client:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "harness", "version": "0.1.0"},
            },
        }
        init_resp = await client.post(url, headers=headers, json=init_payload)
        if init_resp.status_code >= 400:
            raise ValueError(f"MCP initialize HTTP {init_resp.status_code}")
        session_id = init_resp.headers.get("mcp-session-id")
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        await client.post(
            url,
            headers=headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        )
        call_resp = await client.post(
            url,
            headers=headers,
            json={"jsonrpc": "2.0", "id": 2, "method": method, "params": params},
        )
        if call_resp.status_code >= 400:
            raise ValueError(f"MCP {method} HTTP {call_resp.status_code}")
        data = _parse_jsonrpc_body(call_resp.headers.get("content-type", ""), call_resp.text)
        if "error" in data:
            err = data["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise ValueError(f"MCP error: {msg}")
        result = data.get("result")
        return result if isinstance(result, dict) else {}


def _compact_tool_def(raw: dict[str, Any]) -> dict[str, Any]:
    name = str(raw.get("name") or "").strip()
    desc = " ".join(str(raw.get("description") or "").split())[:160]
    schema = raw.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    return {"name": name, "description": desc, "inputSchema": schema}


async def sync_mcp_server_tools(
    db: AsyncSession, server: McpServer
) -> tuple[list[dict[str, Any]], str | None]:
    api_key = decrypt_secret(server.api_key_encrypted)
    try:
        result = await _mcp_request(
            server.base_url,
            api_key,
            "tools/list",
            {},
            actor_id="harness-sync",
            actor_role="admin",
            timeout_sec=25.0,
        )
        raw_tools = result.get("tools") or []
        compact = [
            _compact_tool_def(t)
            for t in raw_tools
            if isinstance(t, dict) and str(t.get("name") or "").strip()
        ]
        compact.sort(key=lambda item: str(item["name"]))
        server.cached_tools_json = json.dumps(compact, ensure_ascii=False)
        server.last_synced_at = utcnow()
        server.last_error = None
        await db.commit()
        await db.refresh(server)
        return compact, None
    except Exception as exc:
        server.last_error = (str(exc) or exc.__class__.__name__)[:300]
        await db.commit()
        await db.refresh(server)
        return parse_cached_tools(server), server.last_error


def parse_cached_tools(server: McpServer) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(server.cached_tools_json or "[]")
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def _allowed_name_set(allowed_tools_csv: str) -> set[str]:
    return {item.strip().lower() for item in (allowed_tools_csv or "").split(",") if item.strip()}


@dataclass(frozen=True)
class McpToolBinding:
    server: McpServer
    tool_name: str
    public_name: str


async def load_allowed_mcp_tools(
    db: AsyncSession, *, user_role: str
) -> tuple[list[dict[str, Any]], dict[str, McpToolBinding]]:
    stmt = select(McpServer).where(McpServer.enabled.is_(True)).order_by(McpServer.name.asc())
    if user_role != "admin":
        stmt = stmt.where(McpServer.allow_all_users.is_(True))
    servers = list((await db.scalars(stmt)).all())

    schemas: list[dict[str, Any]] = []
    dispatch: dict[str, McpToolBinding] = {}
    for srv in servers:
        allow_set = _allowed_name_set(srv.allowed_tools)
        for tool in parse_cached_tools(srv):
            tname = str(tool.get("name") or "").strip()
            if not tname:
                continue
            if allow_set and tname.lower() not in allow_set:
                continue
            pub_name = make_mcp_tool_name(srv.name, tname)
            if pub_name in dispatch:
                continue
            dispatch[pub_name] = McpToolBinding(server=srv, tool_name=tname, public_name=pub_name)
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": pub_name,
                        "description": str(tool.get("description") or f"MCP tool {tname}"),
                        "parameters": tool.get("inputSchema")
                        or {"type": "object", "properties": {}},
                    },
                }
            )
    return schemas, dispatch


async def execute_mcp_tool(
    binding: McpToolBinding,
    arguments: dict[str, Any],
    *,
    actor_id: str,
    actor_role: str,
    use_cache: bool = True,
) -> str:
    allowed = _allowed_name_set(binding.server.allowed_tools)
    if (
        not binding.server.enabled
        or (actor_role != "admin" and not binding.server.allow_all_users)
        or (allowed and binding.tool_name.lower() not in allowed)
    ):
        return "MCP tool denied by server access policy."
    cacheable = (
        bool(actor_id) and use_cache and binding.tool_name in ToolResultCache.CACHEABLE_TOOLS
    )
    cache_key = (
        ToolResultCache.build_key(
            str(binding.server.id),
            binding.tool_name,
            arguments,
            namespace=json.dumps(
                [
                    actor_id,
                    actor_role,
                    binding.server.base_url,
                    binding.server.api_key_encrypted,
                    binding.server.allowed_tools,
                    binding.server.allow_all_users,
                ],
                separators=(",", ":"),
            ),
        )
        if cacheable
        else ""
    )
    if cacheable:
        cached_out = tool_result_cache.get(cache_key)
        if cached_out is not None:
            return cached_out

    api_key = decrypt_secret(binding.server.api_key_encrypted)
    # Map non-admin Harness users to AgentWorkbench's sandbox-enabled 'qa' role.
    mcp_role = "admin" if actor_role == "admin" else "qa"
    try:
        result = await _mcp_request(
            binding.server.base_url,
            api_key,
            "tools/call",
            {"name": binding.tool_name, "arguments": arguments},
            actor_id=actor_id,
            actor_role=mcp_role,
            timeout_sec=60.0,
        )
    except Exception as exc:
        return f"MCP tool error ({binding.server.name}/{binding.tool_name}): {exc}"

    parts: list[str] = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
    raw_text = "\n".join(parts).strip() or json.dumps(result, ensure_ascii=False)[:2000]
    compressed = compress_tool_output(raw_text, max_chars=5000)
    guarded = inspect_text(
        compressed,
        direction="document",
        redact_secrets=True,
        check_injection=False,
    ).sanitized_text
    wrapped = wrap_untrusted_data(
        source=f"mcp:{binding.server.name}/{binding.tool_name}",
        content=guarded,
    )
    if cacheable:
        tool_result_cache.put(cache_key, wrapped, ttl_sec=300)
    return wrapped
