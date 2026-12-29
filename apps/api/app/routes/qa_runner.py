import asyncio
import re
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import Insert as PgInsert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import Insert as SqliteInsert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import QaRunnerLatest, User
from app.schemas.qa_runner import (
    MAX_PROJECTS,
    MAX_REPORT_BYTES,
    QaRunnerReport,
    QaRunnerSummary,
    QaStoredReport,
)
from app.security.deps import require_admin

router = APIRouter(tags=["qa-runner"])


def runner_config() -> tuple[str, list[str]]:
    settings = get_settings()
    key = settings.qa_runner_token.get_secret_value()
    projects = [part.strip() for part in settings.qa_runner_projects.split(",") if part.strip()]
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", key)
        or not 1 <= len(projects) <= MAX_PROJECTS
        or len(set(projects)) != len(projects)
        or any(not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", p) for p in projects)
    ):
        return "", []
    return key, projects


def stamp(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="microseconds")


@router.post("/qa/runner/report", status_code=202)
async def ingest_runner_report(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    key, projects = runner_config()
    if not key:
        raise HTTPException(404, "QA runner disabled")
    supplied = request.headers.get("Authorization", "")
    if not secrets.compare_digest(supplied.encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "Invalid runner credentials")
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "JSON required")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_REPORT_BYTES:
                    raise HTTPException(413, "Report too large")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Report upload timeout") from exc
    try:
        report = QaRunnerReport.model_validate_json(bytes(body))
    except (ValidationError, ValueError) as exc:
        raise HTTPException(422, "Invalid runner report") from exc
    if report.project_id not in projects:
        raise HTTPException(403, "Unknown runner project")
    now = datetime.now(UTC)
    if not now - timedelta(hours=1) <= report.finished_at <= now + timedelta(seconds=60):
        raise HTTPException(422, "Report timestamp outside accepted window")
    finished = stamp(report.finished_at)
    values = dict(
        project_id=report.project_id,
        finished_at=finished,
        received_at=stamp(now),
        report_json=report.model_dump_json(),
    )
    insert: PgInsert | SqliteInsert
    if db.get_bind().dialect.name == "postgresql":
        insert = pg_insert(QaRunnerLatest).values(**values)
    elif db.get_bind().dialect.name == "sqlite":
        insert = sqlite_insert(QaRunnerLatest).values(**values)
    else:
        raise HTTPException(503, "Unsupported QA storage")
    stmt = insert.on_conflict_do_update(
        index_elements=["project_id"],
        set_={name: value for name, value in values.items() if name != "project_id"},
        where=QaRunnerLatest.finished_at < finished,
    ).returning(QaRunnerLatest.project_id)
    stored = (await db.execute(stmt)).scalar_one_or_none() is not None
    await db.commit()
    return {"stored": stored}


@router.get("/admin/qa/runner", response_model=QaRunnerSummary)
async def runner_summary(
    response: Response,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> QaRunnerSummary:
    response.headers["Cache-Control"] = "private, no-store"
    key, projects = runner_config()
    if not key:
        return QaRunnerSummary(enabled=False, projects=[], reports=[])
    records = (
        await db.scalars(
            select(QaRunnerLatest)
            .where(QaRunnerLatest.project_id.in_(projects))
            .order_by(QaRunnerLatest.project_id)
        )
    ).all()
    return QaRunnerSummary(
        enabled=True,
        projects=projects,
        reports=[
            QaStoredReport(
                report=QaRunnerReport.model_validate_json(row.report_json),
                received_at=row.received_at,
            )
            for row in records
        ],
    )
