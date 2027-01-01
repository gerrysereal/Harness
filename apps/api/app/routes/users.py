from typing import Any

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.diagnostics import clear_user_diagnostics, recent_diagnostics
from app.db import get_db
from app.files.storage import resolve_user_storage_path
from app.models import (
    Conversation,
    Message,
    SecurityFindingCollection,
    SecurityProject,
    UploadedFile,
    UsageLog,
)
from app.schemas.auth import UserPublic, UserUpdateRequest
from app.schemas.conversation import ConversationOut, MessageOut
from app.schemas.files import FileOut
from app.schemas.security_findings import finding_list
from app.schemas.usage import UsageLogOut
from app.security.cookies import clear_session_cookies
from app.security.deps import AuthContext, get_current_auth, require_csrf

router = APIRouter(prefix="/users", tags=["users"])


@router.patch("/me", response_model=UserPublic)
async def update_me(
    payload: UserUpdateRequest,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> UserPublic:
    user = auth.user
    if payload.display_name is not None:
        user.display_name = payload.display_name.strip()
    if payload.locale is not None:
        user.locale = payload.locale
    await db.commit()
    await db.refresh(user)
    return UserPublic.model_validate(user)


@router.get("/me/export")
async def export_my_data(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    convs = (
        await db.scalars(
            select(Conversation)
            .where(Conversation.user_id == auth.user.id)
            .order_by(Conversation.created_at.asc())
        )
    ).all()
    msgs = (
        await db.scalars(
            select(Message)
            .where(Message.user_id == auth.user.id)
            .order_by(Message.created_at.asc())
        )
    ).all()
    files = (
        await db.scalars(
            select(UploadedFile)
            .where(UploadedFile.user_id == auth.user.id)
            .order_by(UploadedFile.created_at.asc())
        )
    ).all()
    usage_rows = (
        await db.scalars(
            select(UsageLog)
            .where(UsageLog.user_id == auth.user.id)
            .order_by(UsageLog.created_at.asc())
        )
    ).all()
    collection = await db.get(SecurityFindingCollection, auth.user.id)
    projects = (await db.scalars(select(SecurityProject).where(
        SecurityProject.user_id == auth.user.id,
    ).order_by(SecurityProject.slot))).all()
    return {
        "security_projects": [
            {"id": str(p.id), "project": p.project, "source_instance": p.source_instance,
             "provenance": p.provenance, "created_at": p.created_at}
            for p in projects
        ],
        "security_findings": (
            finding_list.validate_json(collection.findings_json) if collection else []
        ),
        "user": UserPublic.model_validate(auth.user).model_dump(mode="json"),
        "conversations": [ConversationOut.model_validate(c).model_dump(mode="json") for c in convs],
        "messages": [MessageOut.model_validate(m).model_dump(mode="json") for m in msgs],
        "files": [FileOut.model_validate(f).model_dump(mode="json") for f in files],
        "usage": [UsageLogOut.model_validate(u).model_dump(mode="json") for u in usage_rows],
        "gateway_diagnostics": [
            item.model_dump(mode="json") for item in recent_diagnostics(auth.user.id)
        ],
    }


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_account(
    response: Response,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    files = (
        await db.scalars(select(UploadedFile).where(UploadedFile.user_id == auth.user.id))
    ).all()
    disk_paths = [resolve_user_storage_path(f.stored_rel_path) for f in files]
    user_id = auth.user.id
    await db.delete(auth.user)
    await db.commit()
    clear_user_diagnostics(user_id)
    for p in disk_paths:
        p.unlink(missing_ok=True)
    clear_session_cookies(response)
