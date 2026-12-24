"""Per-user BYOK (Bring Your Own Key) model management routes.

Strictly scoped by auth.user.id (zero IDOR) with SSRF validation on all user-supplied
base URLs and Fernet encryption at rest for user API keys.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.discovery import discover_provider_models, normalize_v1_base
from app.config import get_settings
from app.db import get_db
from app.models import ModelConfig
from app.security.crypto import encrypt_secret
from app.security.deps import AuthContext, get_current_auth, require_csrf
from app.tools.web import SSRFBlockedError, validate_public_url

router = APIRouter(prefix="/my-models", tags=["my-models"])

MAX_USER_BYOK_MODELS = 30

_FAMILY_MAP: tuple[tuple[str, str], ...] = (
    ("deepseek", "Model DeepSeek"),
    ("glm", "Model GLM"),
    ("kimi", "Model Kimi"),
    ("mimo", "Model Mimo"),
    ("qwen", "Model Qwen"),
    ("llama", "Model Llama"),
    ("claude", "Model Claude"),
    ("gemini", "Model Gemini"),
    ("gemma", "Model Gemma"),
    ("mistral", "Model Mistral"),
    ("mixtral", "Model Mistral"),
    ("gpt", "Model OpenAI"),
    ("o1", "Model OpenAI"),
    ("o3", "Model OpenAI"),
    ("o4", "Model OpenAI"),
)


def detect_model_group(model_id: str) -> str:
    tail = model_id.strip().lower().split("/")[-1]
    for prefix, label in _FAMILY_MAP:
        if tail == prefix or (
            tail.startswith(prefix)
            and len(tail) > len(prefix)
            and (tail[len(prefix)] in ("-", "_", ":", ".") or tail[len(prefix)].isdigit())
        ):
            return label
    head = re.split(r"[:_\-.]+", tail)[0]
    return f"Model {head.capitalize()}" if head else "Model Lainnya"


async def _validate_user_base_url(raw_url: str) -> str:
    clean = normalize_v1_base(raw_url)
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Base URL must start with https:// or http://",
        )
    if get_settings().app_env != "development":
        if parsed.scheme != "https":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Base URL must use https://",
            )
        try:
            await validate_public_url(clean)
        except SSRFBlockedError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Blocked Base URL: {exc}",
            ) from exc
    return clean


class DiscoverUserModelsRequest(BaseModel):
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str = Field(default="", max_length=500)


class BatchModelItem(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    display_name: str = Field(default="", max_length=160)
    group_name: str = Field(default="", max_length=120)
    context_limit: int = Field(default=16384, ge=512, le=2_000_000)
    max_output: int = Field(default=4096, ge=128, le=128_000)
    supports_tools: bool = True


class BatchAddUserModelsRequest(BaseModel):
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str = Field(default="", max_length=500)
    group_name: str = Field(default="", max_length=120)
    models: list[BatchModelItem] = Field(min_length=1, max_length=30)


class UserModelPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    group_name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None


def _serialize_user_model(m: ModelConfig) -> dict[str, Any]:
    return {
        "id": m.id,
        "upstream_model_id": m.effective_upstream_id,
        "display_name": m.display_name,
        "group_name": m.provider_name or detect_model_group(m.effective_upstream_id),
        "base_url": m.base_url,
        "has_api_key": bool(m.api_key_encrypted),
        "context_limit": m.context_limit,
        "max_output": m.max_output,
        "supports_tools": m.supports_tools,
        "enabled": m.enabled,
    }


@router.get("")
async def list_my_models(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(ModelConfig)
            .where(ModelConfig.owner_user_id == auth.user.id)
            .order_by(ModelConfig.provider_name.asc(), ModelConfig.display_name.asc())
        )
    ).all()
    return [_serialize_user_model(r) for r in rows]


@router.post("/discover")
async def discover_my_models(
    payload: DiscoverUserModelsRequest,
    _auth: AuthContext = Depends(require_csrf),
) -> dict[str, Any]:
    clean_url = await _validate_user_base_url(payload.base_url)
    try:
        found = await discover_provider_models(
            base_url=clean_url,
            api_key=payload.api_key.strip(),
            kind="openai",
            public_only=get_settings().app_env != "development",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gagal mengambil daftar model: {exc}",
        ) from exc
    return {
        "models": [
            {
                "id": dm.id,
                "display_name": dm.display_name,
                "group": detect_model_group(dm.id),
                "context_limit": dm.context_limit,
                "max_output": dm.max_output,
                "supports_tools": dm.supports_tools,
            }
            for dm in found
        ]
    }


@router.post("/batch", status_code=status.HTTP_201_CREATED)
async def batch_add_my_models(
    payload: BatchAddUserModelsRequest,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    clean_url = await _validate_user_base_url(payload.base_url)
    existing_count = int(
        (
            await db.scalar(
                select(func.count(ModelConfig.id)).where(ModelConfig.owner_user_id == auth.user.id)
            )
        )
        or 0
    )
    prefix = f"u:{auth.user.id.hex[:8]}:"
    enc_key = encrypt_secret(payload.api_key.strip())
    saved: list[ModelConfig] = []

    for item in payload.models:
        raw_id = item.id.strip()
        scoped_id = f"{prefix}{raw_id}"[:120]
        grp = (item.group_name.strip() or payload.group_name.strip() or detect_model_group(raw_id))[
            :120
        ]
        if not grp.lower().startswith("api saya"):
            grp = f"API Saya · {grp}"[:120]
        display = (item.display_name.strip() or raw_id)[:160]

        existing = await db.scalar(
            select(ModelConfig).where(
                ModelConfig.id == scoped_id,
                ModelConfig.owner_user_id == auth.user.id,
            )
        )
        if existing is not None:
            existing.base_url = clean_url
            if payload.api_key.strip():
                existing.api_key_encrypted = enc_key
            existing.display_name = display
            existing.provider_name = grp
            existing.context_limit = item.context_limit
            existing.max_output = min(item.max_output, max(512, item.context_limit // 2))
            existing.supports_tools = item.supports_tools
            existing.enabled = True
            saved.append(existing)
        else:
            if existing_count >= MAX_USER_BYOK_MODELS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Maksimal {MAX_USER_BYOK_MODELS} model pribadi per akun",
                )
            row = ModelConfig(
                id=scoped_id,
                upstream_model_id=raw_id,
                owner_user_id=auth.user.id,
                display_name=display,
                provider_name=grp,
                base_url=clean_url,
                api_key_encrypted=enc_key,
                context_limit=item.context_limit,
                max_output=min(item.max_output, max(512, item.context_limit // 2)),
                temperature=0.3,
                supports_tools=item.supports_tools,
                concurrency_limit=3,
                enabled=True,
            )
            db.add(row)
            saved.append(row)
            existing_count += 1

    await db.commit()
    for row in saved:
        await db.refresh(row)
    return [_serialize_user_model(r) for r in saved]


@router.patch("/{model_id:path}")
async def patch_my_model(
    model_id: str,
    payload: UserModelPatch,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.scalar(
        select(ModelConfig).where(
            ModelConfig.id == model_id,
            ModelConfig.owner_user_id == auth.user.id,
        )
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    if payload.display_name is not None:
        row.display_name = payload.display_name.strip()
    if payload.group_name is not None:
        row.provider_name = payload.group_name.strip()
    if payload.enabled is not None:
        row.enabled = payload.enabled
    await db.commit()
    await db.refresh(row)
    return _serialize_user_model(row)


@router.delete("/{model_id:path}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_model(
    model_id: str,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    row = await db.scalar(
        select(ModelConfig).where(
            ModelConfig.id == model_id,
            ModelConfig.owner_user_id == auth.user.id,
        )
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    await db.delete(row)
    await db.commit()
