import asyncio
import json
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import Insert as PgInsert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import Insert as SqliteInsert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import get_capacity_auth
from app.chat.finding_analysis import (
    FindingAnalysisBlocked,
    finding_payload,
    preview_fingerprint,
    token_estimates,
)
from app.chat.provider import ChatProvider
from app.chat.service import get_chat_provider, resolve_model
from app.config import get_settings
from app.db import get_db
from app.models import ModelConfig, SecurityFindingCollection, User
from app.routes.openai_v1 import execute_chat_completion
from app.schemas.openai_v1 import OpenAIChatRequest
from app.schemas.security_findings import (
    MAX_COLLECTION_BYTES,
    MAX_FINDINGS,
    MAX_REQUEST_BYTES,
    FindingAnalysisRequest,
    FindingAnalysisRun,
    FindingsCollection,
    RemoveFinding,
    ReviewedFinding,
    SaveFindings,
    finding_list,
)
from app.security.deps import AuthContext, require_admin, require_admin_csrf
from app.security.guard import parse_blocklist
from app.tools.settings import get_guard_settings

router = APIRouter(prefix="/admin/security/findings", tags=["security-findings"])


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


async def _body[Payload: BaseModel](request: Request, schema: type[Payload]) -> Payload:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_REQUEST_BYTES:
                    raise HTTPException(413, "Metadata request too large")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Metadata upload timeout") from exc
    try:
        # Reject duplicates and nonfinite constants before schema validation.
        def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
            items: dict[str, object] = {}
            for key, value in pairs:
                if key in items:
                    raise ValueError("Duplicate field")
                items[key] = value
            return items

        def bad_constant(_: str) -> None:
            raise ValueError("Invalid constant")

        parsed = json.loads(bytes(body), object_pairs_hook=unique, parse_constant=bad_constant)
        return schema.model_validate(parsed)
    except (ValidationError, ValueError, RecursionError, UnicodeError):
        # Never echo metadata in validation errors.
        raise HTTPException(422, "Invalid reviewed metadata") from None


async def _load(db: AsyncSession, admin: User) -> FindingsCollection:
    row = await db.scalar(
        select(SecurityFindingCollection).where(SecurityFindingCollection.user_id == admin.id)
    )
    if row is None:
        return FindingsCollection(revision=0, updated_at=None, findings=[])
    try:
        return FindingsCollection(
            revision=row.revision,
            updated_at=row.updated_at,
            findings=finding_list.validate_json(row.findings_json),
        )
    except ValidationError:
        raise HTTPException(500, "Stored metadata unavailable") from None


def _check_revision(current: FindingsCollection, expected: int) -> None:
    if current.revision != expected:
        raise HTTPException(409, "Findings changed; refresh before retry")


async def _write(
    db: AsyncSession, admin: User, current: FindingsCollection, findings: list[ReviewedFinding],
) -> FindingsCollection:
    if findings == current.findings:
        return current
    if len(findings) > MAX_FINDINGS:
        raise HTTPException(409, "Finding capacity reached")
    serialized = finding_list.dump_json(findings)
    preview_overhead = len(b'{"schema_version":1,"format":"harness-security-preview","findings":}')
    if len(serialized) + preview_overhead > MAX_COLLECTION_BYTES:
        raise HTTPException(413, "Saved metadata exceeds capacity")
    stamp = datetime.now(UTC).isoformat(timespec="milliseconds")
    values = {
        "revision": current.revision + 1, "updated_at": stamp,
        "findings_json": serialized.decode("utf-8"),
    }
    if current.revision == 0:
        stmt: PgInsert | SqliteInsert
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            stmt = pg_insert(SecurityFindingCollection).values(user_id=admin.id, **values)
        elif dialect == "sqlite":
            stmt = sqlite_insert(SecurityFindingCollection).values(user_id=admin.id, **values)
        else:
            raise HTTPException(503, "Unsupported findings storage")
        result = await db.execute(
            stmt.on_conflict_do_nothing(index_elements=["user_id"]).returning(
                SecurityFindingCollection.user_id
            )
        )
    else:
        result = await db.execute(
            update(SecurityFindingCollection)
            .where(
                SecurityFindingCollection.user_id == admin.id,
                SecurityFindingCollection.revision == current.revision,
            )
            .values(**values)
            .returning(SecurityFindingCollection.user_id)
        )
    if result.scalar_one_or_none() is None:
        await db.rollback()
        raise HTTPException(409, "Findings changed; refresh before retry")
    await db.commit()
    return FindingsCollection(
        revision=current.revision + 1, updated_at=stamp, findings=findings
    )


@router.get("", response_model=FindingsCollection)
async def list_findings(
    response: Response, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db),
) -> FindingsCollection:
    _no_store(response)
    return await _load(db, admin)


@router.post("", response_model=FindingsCollection)
async def save_findings(
    request: Request, response: Response, admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> FindingsCollection:
    _no_store(response)
    payload = await _body(request, SaveFindings)
    current = await _load(db, admin)
    _check_revision(current, payload.expected_revision)
    merged = {f.identity(): f for f in current.findings}
    for finding in payload.findings:
        previous = merged.get(finding.identity())
        if previous is not None and previous != finding:
            raise HTTPException(409, "Conflicting finding metadata; no records changed")
        merged[finding.identity()] = finding
    return await _write(db, admin, current, list(merged.values()))


@router.post("/remove", response_model=FindingsCollection)
async def remove_finding(
    request: Request, response: Response, admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> FindingsCollection:
    _no_store(response)
    payload = await _body(request, RemoveFinding)
    current = await _load(db, admin)
    _check_revision(current, payload.expected_revision)
    remaining = [f for f in current.findings if f.identity() != payload.identity()]
    if len(remaining) == len(current.findings):
        raise HTTPException(404, "Finding not found")
    return await _write(db, admin, current, remaining)


async def _analysis_context(
    db: AsyncSession, admin: User, body: FindingAnalysisRequest,
) -> tuple[OpenAIChatRequest, ModelConfig, str]:
    current = await _load(db, admin)
    _check_revision(current, body.expected_revision)
    finding = next((f for f in current.findings if f.identity() == body.identity()), None)
    if finding is None:
        raise HTTPException(404, "Finding not found")
    model = await resolve_model(db, body.model_id, None, user_id=admin.id)
    guard = await get_guard_settings(db)
    try:
        payload = finding_payload(
            finding, model.id, body.locale, blocklist=parse_blocklist(guard.custom_blocklist),
        )
    except FindingAnalysisBlocked:
        raise HTTPException(422, "Review finding metadata before analysis") from None
    key = preview_fingerprint(
        payload, identity=finding.identity(), user_id=str(admin.id), revision=current.revision,
        model_version=str(model.updated_at),
    )
    return payload, model, key


@router.post("/analysis/preview")
async def analysis_preview(
    request: Request, response: Response, admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Inspect exact minimized data and local estimates; never invoke the provider."""
    _no_store(response)
    body = await _body(request, FindingAnalysisRequest)
    payload, model, key = await _analysis_context(db, admin, body)
    system, finding = token_estimates(payload)
    settings = get_settings()
    available = model.context_limit - settings.context_margin_tokens - system - finding
    allowed_output = min(model.max_output, available)
    if settings.api_max_output_tokens > 0:
        allowed_output = min(allowed_output, settings.api_max_output_tokens)
    if allowed_output < 1 or (
        settings.api_max_input_tokens > 0 and system + finding > settings.api_max_input_tokens
    ):
        raise HTTPException(400, "Finding context exceeds configured model/API limits")
    return {
        "preview_key": key,
        "model_id": model.id,
        "system_estimate": system,
        "finding_estimate": finding,
        "tool_estimate": 0,
        "input_estimate": system + finding,
        "configured_max_output": allowed_output,
        "data": json.loads(payload.messages[1].content),
    }


@router.post("/analysis", response_model=None)
async def analyze_finding(
    request: Request, auth: AuthContext = Depends(get_capacity_auth),
    db: AsyncSession = Depends(get_db), provider: ChatProvider = Depends(get_chat_provider),
) -> JSONResponse:
    if auth.user.role != "admin":
        raise HTTPException(403, "Admin role required")
    body = await _body(request, FindingAnalysisRun)
    payload, _model, key = await _analysis_context(db, auth.user, body)
    if not secrets.compare_digest(key, body.preview_key):
        raise HTTPException(409, "Finding or model changed; preview again")
    # Keep the exact-cache identity scoped; no semantic re-use and no raw source identifiers
    # in provider data. Revision is already part of the preview approval, not the cache key.
    namespace = json.dumps(body.identity(), separators=(",", ":"))
    try:
        result = await execute_chat_completion(
            payload, request, auth.user, db, provider, analysis_namespace=namespace,
        )
    except HTTPException as exc:
        # Never mirror arbitrary upstream error text into the finding UI.
        if exc.status_code == 502:
            raise HTTPException(502, "Analysis provider failed; no automatic retry") from None
        raise
    if not isinstance(result, JSONResponse):
        raise HTTPException(502, "Unexpected analysis response")
    value = json.loads(bytes(result.body))
    choice = value["choices"][0]
    return JSONResponse({
        "model_id": value["model"],
        "request_id": value["id"],
        "analysis": choice["message"]["content"],
        "finish_reason": choice["finish_reason"],
        "usage": value["usage"],
        "cache": result.headers.get("X-Harness-Cache", "MISS"),
        "estimated_input": int(result.headers.get("X-Harness-Estimated-Input", "0")),
        "tokens_saved": int(result.headers.get("X-Harness-Tokens-Saved", "0")),
    }, headers={"Cache-Control": "private, no-store"})
