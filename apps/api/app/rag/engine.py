"""Hybrid BM25 + Char-Trigram Knowledge Base RAG Engine (< 10 ms, zero ML RAM overhead).

Works identically on PostgreSQL (production) and SQLite (tests), enforces strict
user/global collection scoping (zero IDOR), and wraps every retrieved snippet
inside <untrusted_data> delimiters with numbered citations [KB-1], [KB-2], ...
"""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.files.context import wrap_untrusted_data
from app.models import KbChunk, KbCollection, KbDocument

_WORD_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = frozenset(
    {
        "yang",
        "dan",
        "di",
        "ke",
        "dari",
        "untuk",
        "dengan",
        "pada",
        "ini",
        "itu",
        "atau",
        "apa",
        "bagaimana",
        "cara",
        "tolong",
        "jelaskan",
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "how",
        "what",
    }
)


@dataclass(frozen=True)
class RagHit:
    citation: str
    collection_id: str
    collection_name: str
    document_id: str
    document_title: str
    chunk_index: int
    score: float
    token_count: int
    content: str
    preview: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "citation": self.citation,
            "collection_id": self.collection_id,
            "collection_name": self.collection_name,
            "document_id": self.document_id,
            "document_title": self.document_title,
            "chunk_index": self.chunk_index,
            "score": round(self.score, 4),
            "token_count": self.token_count,
            "preview": self.preview,
        }


def _tokenize(text: str) -> list[str]:
    raw = _WORD_RE.findall((text or "").lower())
    filtered = [w for w in raw if len(w) >= 2 and w not in _STOPWORDS]
    return filtered or raw


def _trigrams(tokens: list[str]) -> Counter[str]:
    c: Counter[str] = Counter()
    for tok in tokens:
        if len(tok) < 3:
            c[tok] += 1
            continue
        for i in range(len(tok) - 2):
            c[tok[i : i + 3]] += 1
    return c


def _cosine_counter(a: Counter[str], norm_a: float, b: Counter[str]) -> float:
    if norm_a <= 0.0 or not b:
        return 0.0
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_b <= 0.0:
        return 0.0
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    dot = sum(v * large.get(k, 0) for k, v in small.items())
    return dot / (norm_a * norm_b)


def rank_chunks_hybrid(
    query: str,
    candidates: list[tuple[KbChunk, KbDocument, KbCollection]],
    *,
    top_k: int = 4,
    min_score: float = 0.08,
) -> list[RagHit]:
    if not query.strip() or not candidates:
        return []
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []
    q_unique = set(q_tokens)
    q_trigrams = _trigrams(q_tokens)
    q_tri_norm = math.sqrt(sum(v * v for v in q_trigrams.values()))
    q_lower = " ".join(q_tokens)

    # Compute corpus document frequencies for BM25
    doc_tokens_list: list[list[str]] = []
    df: Counter[str] = Counter()
    total_len = 0
    for ch, doc, _col in candidates:
        toks = _tokenize(f"{doc.title} {ch.content}")
        doc_tokens_list.append(toks)
        total_len += len(toks)
        for t in set(toks):
            if t in q_unique:
                df[t] += 1

    n_docs = len(candidates)
    avgdl = max(1.0, total_len / max(1, n_docs))
    k1 = 1.5
    b = 0.75

    scored: list[tuple[float, KbChunk, KbDocument, KbCollection]] = []
    for (ch, doc, col), toks in zip(candidates, doc_tokens_list, strict=True):
        if not toks:
            continue
        tf = Counter(toks)
        dl = len(toks)
        bm25 = 0.0
        for qt in q_unique:
            f = tf.get(qt, 0)
            if f <= 0:
                continue
            idf = math.log((n_docs - df[qt] + 0.5) / (df[qt] + 0.5) + 1.0)
            bm25 += idf * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * (dl / avgdl))))
        # Normalize BM25 roughly to [0, 1] range
        bm25_norm = bm25 / (bm25 + 2.0) if bm25 > 0 else 0.0
        tri_sim = _cosine_counter(q_trigrams, q_tri_norm, _trigrams(toks))
        phrase_boost = 0.15 if (len(q_lower) >= 6 and q_lower in ch.content.lower()) else 0.0
        score = 0.65 * bm25_norm + 0.35 * tri_sim + phrase_boost
        if score >= min_score:
            scored.append((score, ch, doc, col))

    scored.sort(key=lambda item: item[0], reverse=True)
    hits: list[RagHit] = []
    for idx, (score, ch, doc, col) in enumerate(scored[:top_k], start=1):
        hits.append(
            RagHit(
                citation=f"KB-{idx}",
                collection_id=str(col.id),
                collection_name=col.name,
                document_id=str(doc.id),
                document_title=doc.title,
                chunk_index=ch.chunk_index,
                score=min(1.0, score),
                token_count=ch.token_count,
                content=ch.content,
                preview=ch.content[:220].replace("\n", " ").strip(),
            )
        )
    return hits


async def search_knowledge_base(
    db: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    *,
    collection_ids: list[uuid.UUID] | None = None,
    top_k: int = 4,
    max_tokens: int = 1600,
) -> tuple[str, list[RagHit]]:
    """Retrieve grounded RAG snippets scoped strictly to user's private + global collections."""
    access_filter = or_(
        KbCollection.owner_user_id == user_id,
        KbCollection.is_global.is_(True),
    )
    stmt = (
        select(KbChunk, KbDocument, KbCollection)
        .join(KbDocument, KbChunk.document_id == KbDocument.id)
        .join(KbCollection, KbChunk.collection_id == KbCollection.id)
        .where(access_filter)
    )
    if collection_ids:
        stmt = stmt.where(KbCollection.id.in_(collection_ids))
    # Cap scanned chunks to keep latency deterministic on small VPS/PaaS
    rows = list((await db.execute(stmt.limit(1500))).all())
    if not rows:
        return "", []

    candidates = [(r[0], r[1], r[2]) for r in rows]
    ranked = rank_chunks_hybrid(query, candidates, top_k=top_k)
    if not ranked:
        return "", []

    blocks: list[str] = []
    kept: list[RagHit] = []
    used_tokens = 0
    for hit in ranked:
        if used_tokens + hit.token_count > max_tokens and kept:
            break
        used_tokens += max(1, hit.token_count)
        kept.append(hit)
        src = f"kb:{hit.collection_name}/{hit.document_title}#chunk-{hit.chunk_index}"
        blocks.append(
            wrap_untrusted_data(src, f"[{hit.citation}] {hit.document_title}\n{hit.content}")
        )

    if not blocks:
        return "", []
    header = (
        "Referensi Knowledge Base terverifikasi (cantumkan sitasi seperti [KB-1] "
        "saat mengutip fakta dari dokumen berikut):\n"
    )
    return header + "\n\n".join(blocks), kept
