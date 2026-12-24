import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.optimizer import response_cache, semantic_cache, tool_result_cache
from app.chat.router import get_router_settings, update_router_settings
from app.db import get_db
from app.models.mcp_server import McpServer
from app.security.crypto import encrypt_secret
from app.security.deps import AuthContext, require_admin, require_admin_csrf
from app.tools.mcp_client import parse_cached_tools, sync_mcp_server_tools
from app.tools.settings import get_optimizer_settings, update_optimizer_settings

router = APIRouter(prefix="/admin", tags=["admin-mcp"])


class McpServerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str = Field(default="", max_length=500)
    enabled: bool = True
    allow_all_users: bool = False
    allowed_tools: str = Field(default="", max_length=2000)


class McpServerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, min_length=8, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None
    allow_all_users: bool | None = None
    allowed_tools: str | None = Field(default=None, max_length=2000)


class OptimizerUpdate(BaseModel):
    compress_context: bool | None = None
    response_cache: bool | None = None
    semantic_cache: bool | None = None
    tool_cache: bool | None = None
    cache_ttl_sec: int | None = Field(default=None, ge=30, le=86_400)


class RouterSettingsUpdate(BaseModel):
    fast_model: str | None = Field(default=None, max_length=120)
    code_model: str | None = Field(default=None, max_length=120)
    reasoning_model: str | None = Field(default=None, max_length=120)
    vision_model: str | None = Field(default=None, max_length=120)
    fallback_models: list[str] | None = None
    auto_fallback: bool | None = None
    queue_spillover: bool | None = None


def _serialize_mcp(srv: McpServer) -> dict[str, Any]:
    tools = parse_cached_tools(srv)
    return {
        "id": str(srv.id),
        "name": srv.name,
        "base_url": srv.base_url,
        "has_api_key": bool(srv.api_key_encrypted),
        "enabled": srv.enabled,
        "allow_all_users": srv.allow_all_users,
        "allowed_tools": srv.allowed_tools,
        "tool_count": len(tools),
        "tool_names": [str(t.get("name", "")) for t in tools],
        "last_synced_at": srv.last_synced_at.isoformat() if srv.last_synced_at else None,
        "last_error": srv.last_error,
    }


@router.get("/mcp-servers")
async def list_mcp_servers(
    _auth: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (await db.scalars(select(McpServer).order_by(McpServer.name.asc()))).all()
    return [_serialize_mcp(r) for r in rows]


@router.post("/mcp-servers", status_code=status.HTTP_201_CREATED)
async def create_mcp_server(
    payload: McpServerCreate,
    _auth: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    existing = await db.scalar(select(McpServer).where(McpServer.name == payload.name.strip()))
    if existing is not None:
        raise HTTPException(status_code=409, detail="MCP server name already exists")
    srv = McpServer(
        name=payload.name.strip(),
        base_url=payload.base_url.strip().rstrip("/"),
        api_key_encrypted=encrypt_secret(payload.api_key.strip()),
        enabled=payload.enabled,
        allow_all_users=payload.allow_all_users,
        allowed_tools=payload.allowed_tools.strip(),
    )
    db.add(srv)
    await db.commit()
    await db.refresh(srv)
    await sync_mcp_server_tools(db, srv)
    return _serialize_mcp(srv)


@router.patch("/mcp-servers/{server_id}")
async def update_mcp_server(
    server_id: uuid.UUID,
    payload: McpServerUpdate,
    _auth: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    srv = await db.get(McpServer, server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    if payload.name is not None:
        srv.name = payload.name.strip()
    if payload.base_url is not None:
        srv.base_url = payload.base_url.strip().rstrip("/")
    if payload.api_key is not None and payload.api_key.strip():
        srv.api_key_encrypted = encrypt_secret(payload.api_key.strip())
    if payload.enabled is not None:
        srv.enabled = payload.enabled
    if payload.allow_all_users is not None:
        srv.allow_all_users = payload.allow_all_users
    if payload.allowed_tools is not None:
        srv.allowed_tools = payload.allowed_tools.strip()
    await db.commit()
    await db.refresh(srv)
    return _serialize_mcp(srv)


@router.post("/mcp-servers/{server_id}/sync")
async def sync_mcp_server(
    server_id: uuid.UUID,
    _auth: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    srv = await db.get(McpServer, server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    await sync_mcp_server_tools(db, srv)
    return _serialize_mcp(srv)


@router.delete("/mcp-servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mcp_server(
    server_id: uuid.UUID,
    _auth: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    srv = await db.get(McpServer, server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    await db.delete(srv)
    await db.commit()


@router.get("/optimizer")
async def get_optimizer(
    _auth: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await get_optimizer_settings(db)
    return {
        "compress_context": cfg.compress_context,
        "response_cache": cfg.response_cache,
        "semantic_cache": cfg.semantic_cache,
        "tool_cache": cfg.tool_cache,
        "cache_ttl_sec": cfg.cache_ttl_sec,
        "stats": response_cache.stats(),
    }


@router.patch("/optimizer")
async def patch_optimizer(
    payload: OptimizerUpdate,
    _auth: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await update_optimizer_settings(
        db,
        compress_context=payload.compress_context,
        response_cache=payload.response_cache,
        semantic_cache=payload.semantic_cache,
        tool_cache=payload.tool_cache,
        cache_ttl_sec=payload.cache_ttl_sec,
    )
    return {
        "compress_context": cfg.compress_context,
        "response_cache": cfg.response_cache,
        "semantic_cache": cfg.semantic_cache,
        "tool_cache": cfg.tool_cache,
        "cache_ttl_sec": cfg.cache_ttl_sec,
        "stats": response_cache.stats(),
    }


@router.post("/optimizer/clear-cache")
async def clear_optimizer_cache(
    _auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    response_cache.clear()
    semantic_cache.clear()
    tool_result_cache.clear()
    return {"cleared": True, "stats": response_cache.stats()}


@router.get("/router")
async def get_router_config(
    _auth: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await get_router_settings(db)
    return cfg.to_dict()


@router.patch("/router")
async def patch_router_config(
    payload: RouterSettingsUpdate,
    _auth: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await update_router_settings(
        db,
        fast_model=payload.fast_model,
        code_model=payload.code_model,
        reasoning_model=payload.reasoning_model,
        vision_model=payload.vision_model,
        fallback_models=payload.fallback_models,
        auto_fallback=payload.auto_fallback,
        queue_spillover=payload.queue_spillover,
    )
    return cfg.to_dict()
