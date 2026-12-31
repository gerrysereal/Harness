"""One bounded, expiring metadata preview inbox. No ARTEX API access or persistence."""

import asyncio
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.evals.artex_findings_sync import IDENTIFIER, MAX_BYTES, TOKEN, validate_preview
from app.models import User
from app.security.deps import require_admin

router = APIRouter(tags=["artex-preview"])
TTL_SECONDS = 900
MIN_INTERVAL_SECONDS = 10


@dataclass(frozen=True)
class Scope:
    owner: uuid.UUID
    token_hash: bytes
    project: str
    source: str


@dataclass(frozen=True)
class Receipt:
    scope: Scope
    received_at: datetime
    preview: dict[str, Any]


class PreviewInbox(BaseModel):
    state: Literal["disabled", "waiting", "available", "expired"]
    received_at: datetime | None = None
    preview: dict[str, Any] | None = None


_latest: Receipt | None = None


def _config() -> tuple[Scope, str] | None:
    settings = get_settings()
    token = settings.artex_findings_token.get_secret_value()
    project, source = settings.artex_findings_project, settings.artex_findings_source_instance
    if (
        not TOKEN.fullmatch(token) or not IDENTIFIER.fullmatch(project)
        or not IDENTIFIER.fullmatch(source)
        or token in (
            settings.qa_runner_token.get_secret_value(),
            settings.artex_status_token.get_secret_value(),
        )
    ):
        return None
    try:
        owner = uuid.UUID(settings.artex_status_owner_id)
    except ValueError:
        return None
    return Scope(owner, hashlib.sha256(token.encode()).digest(), project, source), token


def _now() -> datetime:
    return datetime.now(UTC)


def _prune(scope: Scope | None) -> Receipt | None:
    global _latest
    if _latest is not None and (
        _latest.scope != scope
        or _now() - _latest.received_at >= timedelta(seconds=TTL_SECONDS)
    ):
        previous = _latest
        _latest = None
        return previous if previous.scope == scope else None
    return None


def _rate_limit(scope: Scope) -> None:
    if (
        _latest and _latest.scope == scope
        and _now() - _latest.received_at < timedelta(seconds=MIN_INTERVAL_SECONDS)
    ):
        raise HTTPException(429, "Preview sent too recently", headers={"Retry-After": "10"})


@router.post("/security/artex/preview", status_code=202)
async def ingest_preview(
    request: Request, response: Response, db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    global _latest
    response.headers["Cache-Control"] = "no-store"
    config = _config()
    if config is None:
        _prune(None)
        raise HTTPException(404, "ARTEX preview connector disabled")
    scope, token = config
    if not secrets.compare_digest(
        request.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()
    ):
        raise HTTPException(401, "Invalid connector credentials")
    _prune(scope)
    _rate_limit(scope)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BYTES:
                    raise HTTPException(413, "Preview too large")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Preview upload timeout") from exc
    try:
        preview = validate_preview(bytes(body), scope.project, scope.source)
    except ValueError:
        raise HTTPException(422, "Invalid canonical scoped metadata") from None
    user = await db.get(User, scope.owner)
    if user is None or not user.is_active or user.role != "admin":
        raise HTTPException(403, "Connector owner unavailable")
    if _config() != config:
        raise HTTPException(409, "Connector configuration changed")
    _rate_limit(scope)
    _latest = Receipt(scope, _now(), preview)
    return {"accepted": True}


@router.get("/admin/security/artex/preview", response_model=PreviewInbox)
async def get_preview(response: Response, admin: User = Depends(require_admin)) -> PreviewInbox:
    response.headers["Cache-Control"] = "private, no-store"
    config = _config()
    if config is None:
        _prune(None)
        return PreviewInbox(state="disabled")
    scope, _ = config
    if admin.id != scope.owner:
        return PreviewInbox(state="disabled")
    expired = _prune(scope)
    if expired is not None:
        return PreviewInbox(state="expired", received_at=expired.received_at)
    if _latest is None:
        return PreviewInbox(state="waiting")
    return PreviewInbox(state="available", received_at=_latest.received_at, preview=_latest.preview)
