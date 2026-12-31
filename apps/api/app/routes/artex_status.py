"""One-way, owner-scoped ARTEX health receipts; no engine-control API."""

import asyncio
import hashlib
import json
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.security.deps import require_admin

router = APIRouter(tags=["artex-status"])
MAX_BODY_BYTES = 256
STALE_AFTER_SECONDS = 180
MIN_REPORT_INTERVAL_SECONDS = 10
Health = Literal["ok", "unavailable"]


class Heartbeat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    health: Health


class ConnectorStatus(BaseModel):
    state: Literal["disabled", "waiting", "healthy", "unavailable", "stale"]
    received_at: datetime | None = None
    stale_after_seconds: int = STALE_AFTER_SECONDS


@dataclass(frozen=True)
class Receipt:
    owner_id: uuid.UUID
    token_hash: bytes
    health: Health
    received_at: datetime


_latest: Receipt | None = None


def connector_config() -> tuple[uuid.UUID, str] | None:
    settings = get_settings()
    token = settings.artex_status_token.get_secret_value()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        return None
    try:
        owner = uuid.UUID(settings.artex_status_owner_id)
    except ValueError:
        return None
    # Never reuse the QA runner's credential for another trust boundary.
    if token == settings.qa_runner_token.get_secret_value():
        return None
    return owner, token


def _matches(receipt: Receipt, owner: uuid.UUID, token: str) -> bool:
    return receipt.owner_id == owner and secrets.compare_digest(
        receipt.token_hash, hashlib.sha256(token.encode()).digest()
    )


def _now() -> datetime:
    return datetime.now(UTC)


@router.post("/security/artex/status", status_code=202)
async def ingest_status(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, bool]:
    global _latest
    response.headers["Cache-Control"] = "no-store"
    config = connector_config()
    if config is None:
        raise HTTPException(404, "ARTEX status connector disabled")
    owner, token = config
    supplied = request.headers.get("Authorization", "")
    if not secrets.compare_digest(supplied.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Invalid connector credentials")
    now = _now()
    if (
        _latest and _matches(_latest, owner, token)
        and now - _latest.received_at < timedelta(seconds=MIN_REPORT_INTERVAL_SECONDS)
    ):
        raise HTTPException(429, "Heartbeat too frequent", headers={"Retry-After": "10"})
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise HTTPException(413, "Heartbeat too large")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Heartbeat upload timeout") from exc
    try:
        def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate field")
                result[key] = value
            return result

        raw = json.loads(bytes(body), object_pairs_hook=unique)
        if not isinstance(raw, dict) or type(raw.get("version")) is not int:
            raise ValueError("version required")
        heartbeat = Heartbeat.model_validate(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(422, "Invalid heartbeat") from exc
    # Verify the configured receiver is an active admin. No target IDs, raw
    # engine response, credentials, prompts or reports are accepted from the sender.
    user = await db.get(User, owner)
    if user is None or not user.is_active or user.role != "admin":
        raise HTTPException(403, "Connector owner unavailable")
    now = _now()
    # Check again after awaits to serialize overlapping requests within this process.
    if (
        _latest and _matches(_latest, owner, token)
        and now - _latest.received_at < timedelta(seconds=MIN_REPORT_INTERVAL_SECONDS)
    ):
        raise HTTPException(429, "Heartbeat too frequent", headers={"Retry-After": "10"})
    _latest = Receipt(owner, hashlib.sha256(token.encode()).digest(), heartbeat.health, now)
    return {"accepted": True}


@router.get("/admin/security/artex/status", response_model=ConnectorStatus)
async def get_artex_status(
    response: Response, admin: User = Depends(require_admin)
) -> ConnectorStatus:
    response.headers["Cache-Control"] = "private, no-store"
    config = connector_config()
    if config is None or config[0] != admin.id:
        return ConnectorStatus(state="disabled")
    owner, token = config
    receipt = _latest
    if receipt is None or not _matches(receipt, owner, token):
        return ConnectorStatus(state="waiting")
    if _now() - receipt.received_at >= timedelta(seconds=STALE_AFTER_SECONDS):
        return ConnectorStatus(state="stale", received_at=receipt.received_at)
    return ConnectorStatus(
        state="healthy" if receipt.health == "ok" else "unavailable",
        received_at=receipt.received_at,
    )
