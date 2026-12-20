import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ConversationFile, FileChunk, UploadedFile


def wrap_untrusted_data(source: str, content: str) -> str:
    safe_source = source.replace('"', "'").replace("\n", " ")[:180]
    safe_content = content.replace("</untrusted_data>", "</untrusted_data_escaped>")
    return f'<untrusted_data source="{safe_source}">\n{safe_content}\n</untrusted_data>'


@dataclass(frozen=True)
class SeenFileRecord:
    file_id: str
    filename: str
    chunks_shown: list[int]
    total_chunks: int
    tokens_shown: int
    total_tokens: int
    truncated: bool
    preview: str
    via: str = "attached"

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_id": self.file_id,
            "filename": self.filename,
            "chunks_shown": self.chunks_shown,
            "total_chunks": self.total_chunks,
            "tokens_shown": self.tokens_shown,
            "total_tokens": self.total_tokens,
            "truncated": self.truncated,
            "preview": self.preview,
            "via": self.via,
        }


async def build_attached_file_context(
    db: AsyncSession,
    conv_id: uuid.UUID,
    user_id: uuid.UUID,
    max_file_tokens: int,
) -> tuple[str, list[SeenFileRecord]]:
    stmt = (
        select(UploadedFile)
        .join(ConversationFile, ConversationFile.file_id == UploadedFile.id)
        .where(
            ConversationFile.conversation_id == conv_id,
            ConversationFile.user_id == user_id,
            UploadedFile.user_id == user_id,
        )
        .order_by(ConversationFile.attached_at.asc())
    )
    files = list((await db.scalars(stmt)).all())
    if not files or max_file_tokens <= 0:
        return "", []

    blocks: list[str] = []
    seen: list[SeenFileRecord] = []
    remaining = max_file_tokens

    for f in files:
        chunks = list(
            (
                await db.scalars(
                    select(FileChunk)
                    .where(FileChunk.file_id == f.id, FileChunk.user_id == user_id)
                    .order_by(FileChunk.chunk_index.asc())
                )
            ).all()
        )
        shown_idx: list[int] = []
        shown_parts: list[str] = []
        tokens_used = 0

        for ch in chunks:
            if ch.token_count <= remaining:
                shown_idx.append(ch.chunk_index)
                shown_parts.append(f"[chunk {ch.chunk_index}]\n{ch.content}")
                tokens_used += ch.token_count
                remaining -= ch.token_count
            elif not shown_parts and remaining >= 32:
                cut_chars = max(60, int(remaining * 3.0))
                snippet = ch.content[:cut_chars].rstrip() + "..."
                shown_idx.append(ch.chunk_index)
                shown_parts.append(f"[chunk {ch.chunk_index} truncated]\n{snippet}")
                tokens_used += remaining
                remaining = 0
                break
            else:
                break

        truncated = len(shown_idx) < len(chunks) or (
            len(chunks) > 0 and tokens_used < f.total_tokens
        )
        joined = "\n\n".join(shown_parts)
        if joined:
            label = f"file:{f.original_name} id={f.id} chunks={len(shown_idx)}/{len(chunks)}"
            blocks.append(wrap_untrusted_data(label, joined))
        seen.append(
            SeenFileRecord(
                file_id=str(f.id),
                filename=f.original_name,
                chunks_shown=shown_idx,
                total_chunks=len(chunks),
                tokens_shown=tokens_used,
                total_tokens=f.total_tokens,
                truncated=truncated,
                preview=joined[:240],
                via="attached",
            )
        )

    return "\n\n".join(blocks), seen
