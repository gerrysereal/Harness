import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.files.chunking import chunk_text
from app.files.storage import (
    extract_text_isolated,
    resolve_user_storage_path,
    safe_original_name,
    save_upload,
)
from app.models import Conversation, ConversationFile, FileChunk, UploadedFile
from app.schemas.files import FileOut
from app.security.deps import AuthContext, get_current_auth, require_csrf

router = APIRouter(tags=["files"])


@router.post("/files", response_model=FileOut, status_code=status.HTTP_201_CREATED)
async def upload_file(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> FileOut:
    rel_path, disk_path, ext, size_bytes = await save_upload(auth.user.id, file)
    try:
        text = await extract_text_isolated(disk_path, ext)
    except Exception:
        disk_path.unlink(missing_ok=True)
        raise

    chunks = chunk_text(text, max_chunk_tokens=get_settings().max_chunk_tokens)
    total_tokens = sum(c.token_count for c in chunks)
    record = UploadedFile(
        user_id=auth.user.id,
        original_name=safe_original_name(file.filename or "file"),
        stored_rel_path=rel_path,
        content_type=(file.content_type or "application/octet-stream")[:120],
        extension=ext,
        size_bytes=size_bytes,
        total_tokens=total_tokens,
        chunk_count=len(chunks),
        status="ready",
    )
    db.add(record)
    await db.flush()
    for c in chunks:
        db.add(
            FileChunk(
                file_id=record.id,
                user_id=auth.user.id,
                chunk_index=c.index,
                content=c.content,
                token_count=c.token_count,
            )
        )
    await db.commit()
    await db.refresh(record)
    return FileOut.model_validate(record)


@router.get("/files", response_model=list[FileOut])
async def list_files(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[FileOut]:
    rows = (
        await db.scalars(
            select(UploadedFile)
            .where(UploadedFile.user_id == auth.user.id)
            .order_by(UploadedFile.created_at.desc())
        )
    ).all()
    return [FileOut.model_validate(r) for r in rows]


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    file_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    record = await db.scalar(
        select(UploadedFile).where(UploadedFile.id == file_id, UploadedFile.user_id == auth.user.id)
    )
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    disk_path = resolve_user_storage_path(record.stored_rel_path)
    await db.delete(record)
    await db.commit()
    disk_path.unlink(missing_ok=True)


@router.get("/conversations/{conv_id}/files", response_model=list[FileOut])
async def list_conversation_files(
    conv_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[FileOut]:
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.user_id == auth.user.id)
    )
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    rows = (
        await db.scalars(
            select(UploadedFile)
            .join(ConversationFile, ConversationFile.file_id == UploadedFile.id)
            .where(
                ConversationFile.conversation_id == conv_id,
                ConversationFile.user_id == auth.user.id,
                UploadedFile.user_id == auth.user.id,
            )
            .order_by(ConversationFile.attached_at.asc())
        )
    ).all()
    return [FileOut.model_validate(r) for r in rows]


@router.post(
    "/conversations/{conv_id}/files/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def attach_file(
    conv_id: uuid.UUID,
    file_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.user_id == auth.user.id)
    )
    f = await db.scalar(
        select(UploadedFile).where(UploadedFile.id == file_id, UploadedFile.user_id == auth.user.id)
    )
    if conv is None or f is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found")
    exists = await db.scalar(
        select(ConversationFile).where(
            ConversationFile.conversation_id == conv.id,
            ConversationFile.file_id == f.id,
        )
    )
    if exists is None:
        db.add(ConversationFile(conversation_id=conv.id, file_id=f.id, user_id=auth.user.id))
        await db.commit()


@router.delete(
    "/conversations/{conv_id}/files/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def detach_file(
    conv_id: uuid.UUID,
    file_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    link = await db.scalar(
        select(ConversationFile).where(
            ConversationFile.conversation_id == conv_id,
            ConversationFile.file_id == file_id,
            ConversationFile.user_id == auth.user.id,
        )
    )
    if link is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attachment not found")
    await db.delete(link)
    await db.commit()
