import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.files.chunking import chunk_text
from app.files.storage import (
    extract_text_isolated,
    is_image_extension,
    safe_original_name,
    save_upload,
)
from app.models import KbChunk, KbCollection, KbDocument
from app.models.user import utcnow
from app.rag.engine import search_knowledge_base
from app.schemas.kb import (
    KbCollectionCreate,
    KbCollectionOut,
    KbDocumentOut,
    KbNoteCreate,
    KbSearchHitOut,
    KbSearchRequest,
)
from app.security.deps import AuthContext, get_current_auth, require_csrf
from app.security.guard import inspect_text
from app.tools.settings import get_guard_settings

router = APIRouter(prefix="/kb", tags=["knowledge-base"])


async def _get_readable_collection(
    db: AsyncSession, col_id: uuid.UUID, auth: AuthContext
) -> KbCollection:
    col = await db.scalar(
        select(KbCollection).where(
            KbCollection.id == col_id,
            or_(KbCollection.owner_user_id == auth.user.id, KbCollection.is_global.is_(True)),
        )
    )
    if col is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    return col


async def _get_editable_collection(
    db: AsyncSession, col_id: uuid.UUID, auth: AuthContext
) -> KbCollection:
    col = await db.scalar(select(KbCollection).where(KbCollection.id == col_id))
    if col is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    if col.is_global:
        if auth.user.role != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin only")
    elif col.owner_user_id != auth.user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    return col


async def _ingest_text_document(
    db: AsyncSession,
    col: KbCollection,
    user_id: uuid.UUID,
    *,
    title: str,
    raw_text: str,
    source_type: str,
) -> KbDocument:
    gs = await get_guard_settings(db)
    clean_text = raw_text
    if gs.redact_secrets:
        rep = inspect_text(
            raw_text,
            direction="document",
            redact_secrets=True,
            redact_pii_id=gs.redact_pii_id,
            check_injection=False,
        )
        clean_text = rep.sanitized_text

    chunks = chunk_text(clean_text, max_chunk_tokens=get_settings().max_chunk_tokens)
    if not chunks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Dokumen kosong atau tidak terbaca"
        )
    doc = KbDocument(
        collection_id=col.id,
        owner_user_id=user_id,
        title=title.strip()[:255],
        source_type=source_type,
        chunk_count=len(chunks),
        total_tokens=sum(c.token_count for c in chunks),
    )
    db.add(doc)
    await db.flush()
    for c in chunks:
        db.add(
            KbChunk(
                collection_id=col.id,
                document_id=doc.id,
                chunk_index=c.index,
                content=c.content,
                token_count=c.token_count,
            )
        )
    col.updated_at = utcnow()
    await db.commit()
    await db.refresh(doc)
    return doc


@router.get("/collections", response_model=list[KbCollectionOut])
async def list_collections(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[KbCollectionOut]:
    cols = (
        await db.scalars(
            select(KbCollection)
            .where(
                or_(
                    KbCollection.owner_user_id == auth.user.id,
                    KbCollection.is_global.is_(True),
                )
            )
            .order_by(KbCollection.is_global.desc(), KbCollection.updated_at.desc())
        )
    ).all()
    doc_counts = dict(
        (
            await db.execute(
                select(KbDocument.collection_id, func.count(KbDocument.id)).group_by(
                    KbDocument.collection_id
                )
            )
        ).all()
    )
    chunk_counts = dict(
        (
            await db.execute(
                select(KbChunk.collection_id, func.count(KbChunk.id)).group_by(
                    KbChunk.collection_id
                )
            )
        ).all()
    )
    out: list[KbCollectionOut] = []
    for c in cols:
        can_edit = (auth.user.role == "admin") if c.is_global else (c.owner_user_id == auth.user.id)
        out.append(
            KbCollectionOut(
                id=c.id,
                name=c.name,
                description=c.description,
                is_global=c.is_global,
                can_edit=can_edit,
                doc_count=int(doc_counts.get(c.id, 0)),
                chunk_count=int(chunk_counts.get(c.id, 0)),
                created_at=c.created_at,
            )
        )
    return out


@router.post("/collections", response_model=KbCollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    payload: KbCollectionCreate,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> KbCollectionOut:
    is_global = bool(payload.is_global)
    if is_global and auth.user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Hanya admin yang dapat membuat Knowledge Base global",
        )
    col = KbCollection(
        owner_user_id=None if is_global else auth.user.id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        is_global=is_global,
    )
    db.add(col)
    await db.commit()
    await db.refresh(col)
    return KbCollectionOut(
        id=col.id,
        name=col.name,
        description=col.description,
        is_global=col.is_global,
        can_edit=True,
        doc_count=0,
        chunk_count=0,
        created_at=col.created_at,
    )


@router.delete("/collections/{col_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(
    col_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    col = await _get_editable_collection(db, col_id, auth)
    await db.delete(col)
    await db.commit()


@router.get("/collections/{col_id}/documents", response_model=list[KbDocumentOut])
async def list_documents(
    col_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[KbDocumentOut]:
    col = await _get_readable_collection(db, col_id, auth)
    rows = (
        await db.scalars(
            select(KbDocument)
            .where(KbDocument.collection_id == col.id)
            .order_by(KbDocument.created_at.desc())
        )
    ).all()
    return [KbDocumentOut.model_validate(r) for r in rows]


@router.post(
    "/collections/{col_id}/notes",
    response_model=KbDocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_note_document(
    col_id: uuid.UUID,
    payload: KbNoteCreate,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> KbDocumentOut:
    col = await _get_editable_collection(db, col_id, auth)
    doc = await _ingest_text_document(
        db,
        col,
        auth.user.id,
        title=payload.title,
        raw_text=payload.content,
        source_type="note",
    )
    return KbDocumentOut.model_validate(doc)


@router.post(
    "/collections/{col_id}/files",
    response_model=KbDocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_file_document(
    col_id: uuid.UUID,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> KbDocumentOut:
    col = await _get_editable_collection(db, col_id, auth)
    _rel, disk_path, ext, _size = await save_upload(auth.user.id, file)
    try:
        if is_image_extension(ext):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Knowledge Base hanya mendukung dokumen teks/PDF/DOCX/kode, bukan gambar",
            )
        text = await extract_text_isolated(disk_path, ext)
    finally:
        disk_path.unlink(missing_ok=True)
    doc = await _ingest_text_document(
        db,
        col,
        auth.user.id,
        title=safe_original_name(file.filename or "document"),
        raw_text=text,
        source_type="file",
    )
    return KbDocumentOut.model_validate(doc)


@router.delete(
    "/collections/{col_id}/documents/{doc_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_document(
    col_id: uuid.UUID,
    doc_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    col = await _get_editable_collection(db, col_id, auth)
    doc = await db.scalar(
        select(KbDocument).where(KbDocument.id == doc_id, KbDocument.collection_id == col.id)
    )
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    await db.delete(doc)
    col.updated_at = utcnow()
    await db.commit()


@router.post("/search", response_model=list[KbSearchHitOut])
async def search_kb(
    payload: KbSearchRequest,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> list[KbSearchHitOut]:
    _, hits = await search_knowledge_base(
        db,
        auth.user.id,
        payload.query,
        collection_ids=payload.collection_ids or None,
        top_k=payload.top_k,
    )
    return [KbSearchHitOut(**h.to_dict()) for h in hits]
