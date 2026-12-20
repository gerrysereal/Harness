import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.files.context import SeenFileRecord, wrap_untrusted_data
from app.models import ConversationFile, FileChunk, UploadedFile

FILE_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read chunks from a user-owned file by file_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_id": {"type": "string"},
                    "start_chunk": {"type": "integer", "minimum": 0, "default": 0},
                    "max_chunks": {"type": "integer", "minimum": 1, "maximum": 6, "default": 3},
                },
                "required": ["file_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_in_files",
            "description": "Search text inside the current user's files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
                },
                "required": ["query"],
            },
        },
    },
]


async def run_read_file(
    db: AsyncSession,
    user_id: uuid.UUID,
    file_id: str,
    start_chunk: int = 0,
    max_chunks: int = 3,
    max_tokens: int = 1200,
) -> tuple[str, SeenFileRecord | None]:
    try:
        parsed_id = uuid.UUID(file_id)
    except ValueError:
        return "Invalid file_id.", None

    f = await db.scalar(
        select(UploadedFile).where(UploadedFile.id == parsed_id, UploadedFile.user_id == user_id)
    )
    if f is None:
        return "File not found.", None

    safe_start = max(0, start_chunk)
    safe_limit = max(1, min(max_chunks, 6))
    chunks = list(
        (
            await db.scalars(
                select(FileChunk)
                .where(
                    FileChunk.file_id == f.id,
                    FileChunk.user_id == user_id,
                    FileChunk.chunk_index >= safe_start,
                )
                .order_by(FileChunk.chunk_index.asc())
                .limit(safe_limit)
            )
        ).all()
    )
    parts: list[str] = []
    shown_idx: list[int] = []
    tokens_used = 0
    for ch in chunks:
        if tokens_used + ch.token_count > max_tokens and parts:
            break
        parts.append(f"[chunk {ch.chunk_index}]\n{ch.content}")
        shown_idx.append(ch.chunk_index)
        tokens_used += ch.token_count

    body = "\n\n".join(parts) or "(empty range)"
    truncated = len(shown_idx) < f.chunk_count
    wrapped = wrap_untrusted_data(f"read_file:{f.original_name}", body)
    record = SeenFileRecord(
        file_id=str(f.id),
        filename=f.original_name,
        chunks_shown=shown_idx,
        total_chunks=f.chunk_count,
        tokens_shown=tokens_used,
        total_tokens=f.total_tokens,
        truncated=truncated,
        preview=body[:240],
        via="read_file",
    )
    return wrapped, record


async def run_search_in_files(
    db: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    conv_id: uuid.UUID | None = None,
    max_results: int = 4,
) -> tuple[str, list[SeenFileRecord]]:
    term = query.strip()
    if not term:
        return "Empty search query.", []

    stmt = (
        select(FileChunk, UploadedFile)
        .join(UploadedFile, UploadedFile.id == FileChunk.file_id)
        .where(
            FileChunk.user_id == user_id,
            UploadedFile.user_id == user_id,
            FileChunk.content.ilike(f"%{term}%"),
        )
    )
    if conv_id is not None:
        stmt = stmt.join(
            ConversationFile,
            (ConversationFile.file_id == UploadedFile.id)
            & (ConversationFile.conversation_id == conv_id)
            & (ConversationFile.user_id == user_id),
        )
    rows = (
        await db.execute(stmt.order_by(FileChunk.chunk_index.asc()).limit(min(max_results, 8)))
    ).all()
    if not rows:
        return "No matching snippets found.", []

    lines: list[str] = []
    seen_map: dict[str, SeenFileRecord] = {}
    for ch, f in rows:
        snippet = ch.content[:320]
        lines.append(f"[{f.original_name} chunk {ch.chunk_index}]\n{snippet}")
        fid = str(f.id)
        prev = seen_map.get(fid)
        if prev is None:
            seen_map[fid] = SeenFileRecord(
                file_id=fid,
                filename=f.original_name,
                chunks_shown=[ch.chunk_index],
                total_chunks=f.chunk_count,
                tokens_shown=ch.token_count,
                total_tokens=f.total_tokens,
                truncated=f.chunk_count > 1,
                preview=snippet[:240],
                via="search_in_files",
            )
        else:
            merged_idx = [*prev.chunks_shown, ch.chunk_index]
            seen_map[fid] = SeenFileRecord(
                file_id=fid,
                filename=f.original_name,
                chunks_shown=merged_idx,
                total_chunks=f.chunk_count,
                tokens_shown=prev.tokens_shown + ch.token_count,
                total_tokens=f.total_tokens,
                truncated=len(merged_idx) < f.chunk_count,
                preview=prev.preview,
                via="search_in_files",
            )

    wrapped = wrap_untrusted_data(f"search_in_files:{term}", "\n\n".join(lines))
    return wrapped, list(seen_map.values())
