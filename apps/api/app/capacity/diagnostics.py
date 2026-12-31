"""Bounded, process-local diagnostics; never treated as a usage ledger."""

import uuid
from collections import deque
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request

from app.schemas.usage import GatewayDiagnostic

# Separate buffers so bursts of local rejections cannot evict accounting alerts.
_rejections: deque[tuple[uuid.UUID, GatewayDiagnostic]] = deque(maxlen=128)
_accounting: deque[tuple[uuid.UUID, GatewayDiagnostic]] = deque(maxlen=128)


def _route(request: Request) -> str:
    if request.url.path.endswith("/compact/chat/completions"):
        return "compact"
    if request.url.path.endswith("/v1/chat/completions"):
        return "standard"
    return "other"


def _rejection_code(exc: HTTPException) -> str | None:
    # Only fixed, locally generated messages are classified. Never retain raw detail.
    detail = exc.detail
    if not isinstance(detail, str):
        return None
    known = {
        (404, "Selected model is unavailable"): "model_unavailable",
        (503, "No enabled models configured"): "model_catalog_empty",
        (429, "Too many requests. Please try again later."): "rate_limit",
        (429, "Another chat request is still running"): "concurrency_busy",
        (429, "Server chat capacity is full"): "capacity_full",
        (429, "Daily token quota exceeded"): "daily_quota",
        (400, "Estimated prompt exceeds model context limit"): "context_limit",
        (400, "Blocked by AI Guard policy"): "guard_blocked",
    }
    if exc.status_code == 400 and detail.startswith("Estimated input ") and (
        " exceeds API limit " in detail
    ):
        return "input_limit"
    if exc.status_code == 429 and detail.startswith("Daily token quota:"):
        return "daily_quota"
    if exc.status_code == 429 and detail.startswith("AI Guard cooldown active"):
        return "guard_cooldown"
    return known.get((exc.status_code, detail))


def record_local_rejection(
    request: Request, user_id: uuid.UUID, exc: HTTPException
) -> None:
    # Budget/retry rejections that already have usage rows are not duplicated here.
    headers = dict(exc.headers or {})
    if any(key.lower() == "x-harness-request-id" for key in headers):
        return
    code = _rejection_code(exc)
    if code is None:
        return
    request_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    exc.headers = {
        **headers,
        "X-Harness-Request-ID": request_id,
        "X-Harness-Error-Code": code,
    }
    _rejections.append((
        user_id,
        GatewayDiagnostic(
            kind="local_rejection",
            request_id=request_id,
            code=code,
            route=_route(request),
            http_status=exc.status_code,
            tokens_in=0,
            tokens_out=0,
            cached_tokens=0,
            usage_kind="rejected",
            created_at=datetime.now(UTC),
        ),
    ))


def record_accounting_failure(
    *,
    user_id: uuid.UUID,
    request_id: str,
    route: str,
    tokens_in: int,
    tokens_out: int,
    cached_tokens: int,
    usage_kind: str,
) -> None:
    # The failed transaction's outcome may be ambiguous. This is a warning,
    # never an inferred invoice, a replacement row, or a quota adjustment.
    _accounting.append((
        user_id,
        GatewayDiagnostic(
            kind="accounting_uncertain",
            request_id=request_id,
            code="usage_persist_failed",
            route=route,
            http_status=None,
            tokens_in=max(0, tokens_in),
            tokens_out=max(0, tokens_out),
            cached_tokens=max(0, cached_tokens),
            usage_kind=usage_kind,
            created_at=datetime.now(UTC),
        ),
    ))


def recent_diagnostics(user_id: uuid.UUID) -> list[GatewayDiagnostic]:
    cutoff = datetime.now(UTC) - timedelta(hours=24)
    # At most 20 entries of each kind, independently bounded.
    rows = [
        item
        for buffer in (_rejections, _accounting)
        for item in [
            entry for uid, entry in buffer if uid == user_id and entry.created_at >= cutoff
        ][-20:]
    ]
    return sorted(rows, key=lambda row: row.created_at, reverse=True)


def clear_user_diagnostics(user_id: uuid.UUID) -> None:
    for buffer in (_rejections, _accounting):
        remaining = [pair for pair in buffer if pair[0] != user_id]
        buffer.clear()
        buffer.extend(remaining)
