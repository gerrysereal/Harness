from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import enforce_user_rate_limit
from app.db import get_db
from app.models import User
from app.security.api_keys import get_api_key_user
from app.security.deps import get_current_auth, require_csrf
from app.security.guard import inspect_text, log_guard_incident, parse_blocklist
from app.tools.settings import get_guard_settings

router = APIRouter(prefix="/v1/guard", tags=["ai-guard"])


class GuardCheckRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    direction: Literal["input", "output", "document"] = "input"
    redact_secrets: bool = True
    redact_pii_id: bool = True
    check_injection: bool = True
    block_injection: bool = False


class GuardCheckResponse(BaseModel):
    allowed: bool
    action: Literal["allow", "redact", "warn", "block"]
    sanitized_text: str
    findings: list[dict[str, Any]]


async def _get_guard_caller(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> User:
    if request.headers.get("Authorization", "").startswith("Bearer "):
        return await get_api_key_user(request, db)
    auth = await get_current_auth(request, db)
    require_csrf(request, auth)
    return auth.user


@router.post("/check", response_model=GuardCheckResponse)
async def check_guard(
    payload: GuardCheckRequest,
    user: User = Depends(_get_guard_caller),
    db: AsyncSession = Depends(get_db),
) -> GuardCheckResponse:
    enforce_user_rate_limit(user)
    gs = await get_guard_settings(db)
    report = inspect_text(
        payload.text,
        direction=payload.direction,
        redact_secrets=payload.redact_secrets,
        redact_pii_id=payload.redact_pii_id and gs.redact_pii_id,
        check_injection=payload.check_injection,
        block_injection=payload.block_injection,
        custom_blocklist=parse_blocklist(gs.custom_blocklist),
    )
    if report.findings:
        await log_guard_incident(
            db,
            user_id=user.id,
            source="guard_api",
            direction=payload.direction,
            action=report.action,
            findings=report.findings,
        )
    return GuardCheckResponse(
        allowed=report.allowed,
        action=report.action,
        sanitized_text=report.sanitized_text,
        findings=[f.to_dict() for f in report.findings],
    )
