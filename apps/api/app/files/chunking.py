from dataclasses import dataclass

from app.chat.budget import count_tokens


@dataclass(frozen=True)
class TextChunk:
    index: int
    content: str
    token_count: int


def chunk_text(text: str, max_chunk_tokens: int = 400) -> list[TextChunk]:
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    max_chars = max(120, int(max_chunk_tokens * 3.2))
    chunks: list[TextChunk] = []
    paragraphs = cleaned.split("\n\n")
    buf: list[str] = []
    buf_tokens = 0

    def _flush() -> None:
        nonlocal buf, buf_tokens
        if not buf:
            return
        body = "\n\n".join(buf).strip()
        if body:
            chunks.append(
                TextChunk(index=len(chunks), content=body, token_count=count_tokens(body))
            )
        buf = []
        buf_tokens = 0

    for para in paragraphs:
        piece = para.strip()
        if not piece:
            continue
        p_tokens = count_tokens(piece)
        if p_tokens > max_chunk_tokens:
            _flush()
            for start in range(0, len(piece), max_chars):
                sub = piece[start : start + max_chars].strip()
                if sub:
                    chunks.append(
                        TextChunk(index=len(chunks), content=sub, token_count=count_tokens(sub))
                    )
            continue
        if buf and buf_tokens + p_tokens > max_chunk_tokens:
            _flush()
        buf.append(piece)
        buf_tokens += p_tokens

    _flush()
    return chunks
