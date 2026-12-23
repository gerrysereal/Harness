import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.files.chunking import chunk_text
from app.files.storage import (
    IMAGE_MIME_BY_EXT,
    extract_text_isolated,
    is_image_extension,
    resolve_user_storage_path,
    safe_original_name,
    save_upload,
    validate_image_magic,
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
    is_img = is_image_extension(ext)
    try:
        if is_img:
            validate_image_magic(disk_path, ext)
            kb = max(1, size_bytes // 1024)
            img_name = safe_original_name(file.filename or "image")
            text = f"[Gambar terlampir: {img_name} ({ext}, {kb} KB)]"
        else:
            text = await extract_text_isolated(disk_path, ext)
    except Exception:
        disk_path.unlink(missing_ok=True)
        raise

    chunks = chunk_text(text, max_chunk_tokens=get_settings().max_chunk_tokens)
    total_tokens = 256 if is_img else sum(c.token_count for c in chunks)
    mime = (
        IMAGE_MIME_BY_EXT.get(ext, "image/png")
        if is_img
        else (file.content_type or "application/octet-stream")[:120]
    )
    record = UploadedFile(
        user_id=auth.user.id,
        original_name=safe_original_name(file.filename or "file"),
        stored_rel_path=rel_path,
        content_type=mime,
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


@router.get("/files/{file_id}/content")
async def get_file_content(
    file_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    record = await db.scalar(
        select(UploadedFile).where(UploadedFile.id == file_id, UploadedFile.user_id == auth.user.id)
    )
    if record is None or not is_image_extension(record.extension):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")
    disk_path = resolve_user_storage_path(record.stored_rel_path)
    if not disk_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File missing on disk")
    return FileResponse(
        path=disk_path,
        media_type=IMAGE_MIME_BY_EXT.get(record.extension, "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=3600"},
    )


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
