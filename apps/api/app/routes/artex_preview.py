"""Bounded, per-project metadata inboxes. No ARTEX API access or preview persistence."""

import asyncio
import hashlib
import secrets
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.evals.artex_findings_sync import IDENTIFIER, MAX_BYTES, TOKEN, validate_preview
from app.models import SecurityProject, User
from app.routes.security_findings import _body
from app.security.deps import require_admin, require_admin_csrf

router = APIRouter(tags=["artex-preview"])
TTL_SECONDS = 900
MIN_INTERVAL_SECONDS = 10
MAX_INBOX_PROJECTS = 20


@dataclass(frozen=True)
class Scope:
    owner: uuid.UUID
    token_hash: bytes
    project: str | None
    source: str


@dataclass(frozen=True)
class Receipt:
    scope: Scope
    received_at: datetime
    preview: dict[str, Any] | None
    grant_id: uuid.UUID | None = None


class PreviewInbox(BaseModel):
    state: Literal["disabled", "waiting", "available", "expired"]
    received_at: datetime | None = None
    preview: dict[str, Any] | None = None


class InboxEntry(BaseModel):
    project: str
    state: Literal["waiting", "available", "expired"]
    received_at: datetime | None = None
    count: int = 0


class InboxList(BaseModel):
    mode: Literal["disabled", "legacy", "registry"]
    projects: list[InboxEntry] = Field(default_factory=list)


_receipts: dict[str, Receipt] = {}
_last_accepted: tuple[Scope, datetime] | None = None


def _config() -> tuple[Scope, str] | None:
    settings = get_settings()
    token = settings.artex_findings_token.get_secret_value()
    project = None if settings.artex_findings_registry_enabled else settings.artex_findings_project
    source = settings.artex_findings_source_instance
    if (
        not TOKEN.fullmatch(token) or (project is not None and not IDENTIFIER.fullmatch(project))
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


async def _grants(db: AsyncSession, scope: Scope) -> dict[str, uuid.UUID | None]:
    if scope.project is not None:
        return {scope.project: None}
    rows = (await db.scalars(select(SecurityProject).where(
        SecurityProject.user_id == scope.owner,
        SecurityProject.source_instance == scope.source,
    ).order_by(SecurityProject.slot))).all()
    return {row.project: row.id for row in rows}


def _prune(scope: Scope | None, grants: dict[str, uuid.UUID | None]) -> None:
    global _last_accepted
    now = _now()
    if _last_accepted is not None and _last_accepted[0] != scope:
        _last_accepted = None
    for project, receipt in list(_receipts.items()):
        if receipt.scope != scope or project not in grants or receipt.grant_id != grants[project]:
            del _receipts[project]
        elif (
            receipt.preview is not None
            and now - receipt.received_at >= timedelta(seconds=TTL_SECONDS)
        ):
            # Retain only a timestamp for the expired state, not the metadata payload.
            _receipts[project] = replace(receipt, preview=None)


def _rate_limit(scope: Scope) -> None:
    if (
        _last_accepted is not None and _last_accepted[0] == scope
        and _now() - _last_accepted[1] < timedelta(seconds=MIN_INTERVAL_SECONDS)
    ):
        raise HTTPException(429, "Preview sent too recently", headers={"Retry-After": "10"})


def _entry(project: str) -> InboxEntry:
    receipt = _receipts.get(project)
    if receipt is None:
        return InboxEntry(project=project, state="waiting")
    if receipt.preview is None:
        return InboxEntry(project=project, state="expired", received_at=receipt.received_at)
    return InboxEntry(
        project=project, state="available", received_at=receipt.received_at,
        count=len(receipt.preview["findings"]),
    )


@router.post("/security/artex/preview", status_code=202)
async def ingest_preview(
    request: Request, response: Response, db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    global _last_accepted
    response.headers["Cache-Control"] = "no-store"
    config = _config()
    if config is None:
        _prune(None, {})
        raise HTTPException(404, "ARTEX preview connector disabled")
    scope, token = config
    if not secrets.compare_digest(
        request.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()
    ):
        raise HTTPException(401, "Invalid connector credentials")
    project = scope.project or request.headers.get("X-Harness-Project", "")
    if not IDENTIFIER.fullmatch(project):
        raise HTTPException(422, "Registered project label required")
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
        preview = validate_preview(bytes(body), project, scope.source)
    except ValueError:
        raise HTTPException(422, "Invalid canonical scoped metadata") from None
    user = await db.get(User, scope.owner)
    if user is None or not user.is_active or user.role != "admin":
        raise HTTPException(403, "Connector owner unavailable")
    grant_id: uuid.UUID | None = None
    if scope.project is None:
        grant = await db.scalar(select(SecurityProject).where(
            SecurityProject.user_id == scope.owner,
            SecurityProject.project == project,
            SecurityProject.source_instance == scope.source,
        ))
        if grant is None or grant.provenance != preview["findings"][0]["provenance"]:
            raise HTTPException(403, "Metadata project not registered for this provenance")
        grant_id = grant.id
    grants = await _grants(db, scope)
    if _config() != config or project not in grants or grants[project] != grant_id:
        raise HTTPException(409, "Connector configuration changed")
    _prune(scope, grants)
    _rate_limit(scope)
    if project not in _receipts and len(_receipts) >= MAX_INBOX_PROJECTS:
        raise HTTPException(409, "Inbox capacity reached")
    now = _now()
    _receipts[project] = Receipt(scope, now, preview, grant_id)
    _last_accepted = (scope, now)
    return {"accepted": True}


@router.get("/admin/security/artex/preview", response_model=PreviewInbox)
async def get_preview(
    response: Response, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db),
    project: str | None = None,
) -> PreviewInbox:
    response.headers["Cache-Control"] = "private, no-store"
    config = _config()
    if config is None:
        _prune(None, {})
        return PreviewInbox(state="disabled")
    scope, _ = config
    if admin.id != scope.owner:
        return PreviewInbox(state="disabled")
    grants = await _grants(db, scope)
    if _config() != config:
        return PreviewInbox(state="waiting")
    _prune(scope, grants)
    if project is None:
        # Compatibility for the old single-inbox client; new clients select a project.
        project = scope.project or max(
            _receipts, key=lambda label: _receipts[label].received_at, default=None,
        )
    if project is None or project not in grants:
        return PreviewInbox(state="waiting")
    receipt = _receipts.get(project)
    if receipt is None:
        return PreviewInbox(state="waiting")
    if receipt.preview is None:
        return PreviewInbox(state="expired", received_at=receipt.received_at)
    return PreviewInbox(state="available", received_at=receipt.received_at, preview=receipt.preview)


@router.get("/admin/security/artex/inbox", response_model=InboxList)
async def list_inbox(
    response: Response, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db),
) -> InboxList:
    response.headers["Cache-Control"] = "private, no-store"
    config = _config()
    if config is None:
        _prune(None, {})
        return InboxList(mode="disabled")
    scope, _ = config
    if admin.id != scope.owner:
        return InboxList(mode="disabled")
    grants = await _grants(db, scope)
    if _config() != config:
        return InboxList(mode="disabled")
    _prune(scope, grants)
    return InboxList(
        mode="legacy" if scope.project is not None else "registry",
        projects=[_entry(project) for project in grants],
    )


class ProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    project: str = Field(min_length=1, max_length=80)
    provenance: Literal["synthetic", "operator-reviewed"]
    reviewed: Literal[True]

    @field_validator("project")
    @classmethod
    def valid_label(cls, value: str) -> str:
        if not IDENTIFIER.fullmatch(value):
            raise ValueError("Invalid project label")
        return value

    @field_validator("reviewed", mode="before")
    @classmethod
    def explicit_review(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Explicit review required")
        return True


class ProjectRemoval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    id: str = Field(min_length=36, max_length=36)
    confirm: Literal[True]

    @field_validator("confirm", mode="before")
    @classmethod
    def explicit_confirmation(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Explicit confirmation required")
        return True


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    project: str
    source_instance: str
    provenance: str
    created_at: str


class ProjectRegistry(BaseModel):
    mode: Literal["disabled", "legacy", "registry"]
    source_instance: str | None = None
    projects: list[ProjectOut] = Field(default_factory=list)


def _admin_scope(admin: User) -> Scope:
    config = _config()
    if config is None or config[0].owner != admin.id:
        raise HTTPException(403, "Connector owner required")
    return config[0]


@router.get("/admin/security/artex/projects", response_model=ProjectRegistry)
async def list_projects(
    response: Response, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db),
) -> ProjectRegistry:
    response.headers["Cache-Control"] = "private, no-store"
    config = _config()
    if config is None or config[0].owner != admin.id:
        return ProjectRegistry(mode="disabled")
    scope = config[0]
    projects = (await db.scalars(select(SecurityProject).where(
        SecurityProject.user_id == admin.id,
    ).order_by(SecurityProject.slot))).all()
    return ProjectRegistry(
        mode="registry" if scope.project is None else "legacy",
        source_instance=scope.source,
        projects=[ProjectOut.model_validate(p) for p in projects],
    )


@router.post("/admin/security/artex/projects", response_model=ProjectOut, status_code=201)
async def create_project(
    request: Request, response: Response, admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> ProjectOut:
    response.headers["Cache-Control"] = "private, no-store"
    scope = _admin_scope(admin)
    data = await _body(request, ProjectRequest)
    rows = (await db.scalars(select(SecurityProject).where(
        SecurityProject.user_id == admin.id,
    ))).all()
    if any(p.project == data.project and p.source_instance == scope.source for p in rows):
        raise HTTPException(409, "Project already registered")
    slots = {p.slot for p in rows}
    slot = next((n for n in range(1, 21) if n not in slots), None)
    if slot is None:
        raise HTTPException(409, "Registry capacity reached")
    row = SecurityProject(
        user_id=admin.id, slot=slot, project=data.project, source_instance=scope.source,
        provenance=data.provenance, created_at=_now().isoformat(timespec="seconds"),
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Registry changed; refresh before retry") from None
    return ProjectOut.model_validate(row)


@router.post("/admin/security/artex/projects/remove", status_code=204)
async def remove_project(
    request: Request, response: Response, admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    _admin_scope(admin)
    data = await _body(request, ProjectRemoval)
    try:
        project_id = uuid.UUID(data.id)
    except ValueError:
        raise HTTPException(422, "Invalid project ID") from None
    result = await db.execute(delete(SecurityProject).where(
        SecurityProject.id == project_id, SecurityProject.user_id == admin.id,
    ).returning(SecurityProject.id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(404, "Project not found")
    await db.commit()
    for label, receipt in list(_receipts.items()):
        if receipt.scope.owner == admin.id and receipt.grant_id == project_id:
            del _receipts[label]
