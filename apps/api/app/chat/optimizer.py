"""Deterministic token optimizer & LRU/TTL response cache.

Goals:
1. Shrink bloated logs/tool outputs/whitespace deterministically per message so
   prompt prefixes stay byte-identical across turns (maximizing KV/prompt cache).
2. Preserve indentation inside fenced code blocks (never break Python/YAML).
3. Cache exact-match advisory responses (no tools, low temp) in memory to save
   100% of upstream tokens on repeated queries.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict
from dataclasses import dataclass

from app.chat.budget import ChatTurn, count_tokens

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTISPACE_RE = re.compile(r"[ \t]{2,}")


def compress_text_deterministic(text: str, max_chars: int = 12_000) -> str:
    """Deterministic compression that preserves code-block indentation."""
    if not text:
        return ""
    cleaned = _CTRL_RE.sub("", _ANSI_RE.sub("", text))
    lines: list[str] = []
    in_fence = False
    prev_blank = False
    prev_line: str | None = None

    for raw in cleaned.splitlines():
        rstripped = raw.rstrip()
        stripped = rstripped.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            prev_blank = False
            prev_line = None
            lines.append(rstripped)
            continue
        if in_fence:
            # Keep indentation intact inside code blocks; collapse 3+ blank lines.
            if not stripped:
                if not prev_blank:
                    lines.append("")
                prev_blank = True
            else:
                prev_blank = False
                lines.append(rstripped)
            continue
        if not stripped:
            if not prev_blank:
                lines.append("")
            prev_blank = True
            prev_line = None
            continue
        normalized = _MULTISPACE_RE.sub(" ", stripped)
        if normalized == prev_line:
            continue
        prev_blank = False
        prev_line = normalized
        lines.append(normalized)

    joined = "\n".join(lines).strip()
    if len(joined) <= max_chars:
        return joined
    head = (max_chars * 7) // 10
    tail = max_chars - head
    return joined[:head] + "\n[...konteks dipangkas hemat token...]\n" + joined[-tail:]


def compress_tool_output(
    text: str, max_chars: int = 5000, *, track_savings: bool = True
) -> str:
    """Compress verbose tool output (75% head + 25% tail) while preserving evidence."""
    if not text:
        return ""
    cleaned = _CTRL_RE.sub("", _ANSI_RE.sub("", text))
    lines: list[str] = []
    prev_blank = False
    prev_line: str | None = None
    for raw in cleaned.splitlines():
        stripped = _MULTISPACE_RE.sub(" ", raw.rstrip()).strip()
        if not stripped:
            if not prev_blank:
                lines.append("")
            prev_blank = True
            prev_line = None
            continue
        if stripped == prev_line:
            continue
        prev_blank = False
        prev_line = stripped
        lines.append(stripped)
    joined = "\n".join(lines).strip()
    if len(joined) > max_chars:
        head = (max_chars * 3) // 4
        tail = max_chars - head
        result = joined[:head] + "\n[...output tool dipangkas...]\n" + joined[-tail:]
    else:
        result = joined
    if track_savings and len(result) < len(text):
        saved = max(0, count_tokens(text) - count_tokens(result))
        if saved > 0:
            response_cache.record_compression_saved(saved)
    return result


_SQL_TRIGGER_RE = re.compile(
    r"\b(sql|ddl|create\s+table|alter\s+table|drop\s+table|skema|schema|database|postgres|mysql|tabel)\b",
    re.IGNORECASE,
)
_WEB_AUDIT_TRIGGER_RE = re.compile(
    r"(https?://|github\.com|\b(audit|security|keamanan|tls|ssl|header|headers|csp|cors|probe|scan|nuclei|repo|repository|vulnerab|celah|pentest|cek\s+web)\b)",
    re.IGNORECASE,
)
_EXPLICIT_MCP_RE = re.compile(r"\b(mcp|alat|tool|tools)\b", re.IGNORECASE)


def select_relevant_mcp_schemas(
    schemas: list[dict[str, object]],
    prompt_text: str,
    model_id: str | None = None,
) -> tuple[list[dict[str, object]], int]:
    """Attach only relevant MCP tool schemas to save tokens & prevent tool hallucination."""
    if not schemas:
        return [], 0
    text = prompt_text or ""
    if _EXPLICIT_MCP_RE.search(text):
        return schemas, 0

    want_sql = bool(_SQL_TRIGGER_RE.search(text))
    want_web = bool(_WEB_AUDIT_TRIGGER_RE.search(text))
    selected: list[dict[str, object]] = []
    prompt_words = {w for w in re.findall(r"[a-z0-9_]{3,}", text.lower())}

    for item in schemas:
        fn = item.get("function")
        name = str(fn.get("name", "")).lower() if isinstance(fn, dict) else ""
        if "sql" in name or "database" in name:
            if want_sql:
                selected.append(item)
            continue
        if any(k in name for k in ("web", "repo", "github", "nuclei", "devsecops", "audit")):
            if want_web:
                selected.append(item)
            continue
        # Custom external MCP tools: include if any tool/server keyword overlaps prompt
        tokens = set(re.findall(r"[a-z0-9]{3,}", name.replace("_", " ")))
        if tokens & prompt_words:
            selected.append(item)

    if len(selected) < len(schemas):
        before = count_tokens(json.dumps(schemas, ensure_ascii=False), model_id)
        after = count_tokens(json.dumps(selected, ensure_ascii=False), model_id) if selected else 0
        saved = max(0, before - after)
        if saved > 0:
            response_cache.record_compression_saved(saved)
        return selected, saved
    return selected, 0


def optimize_turns(
    turns: list[ChatTurn],
    model_id: str,
    *,
    max_chars_per_turn: int = 12_000,
) -> tuple[list[ChatTurn], int]:
    """Compress each turn independently (prefix-stable) and return (turns, tokens_saved)."""
    optimized: list[ChatTurn] = []
    saved = 0
    for t in turns:
        if t.role == "system":
            optimized.append(t)
            continue
        comp = compress_text_deterministic(t.content, max_chars=max_chars_per_turn)
        if len(comp) < len(t.content):
            before = count_tokens(t.content, model_id)
            after = count_tokens(comp, model_id)
            saved += max(0, before - after)
        optimized.append(ChatTurn(role=t.role, content=comp))
    if saved > 0:
        response_cache.record_compression_saved(saved)
    return optimized, saved


@dataclass
class CachedReply:
    content: str
    tokens_in: int
    tokens_out: int
    expires_at: float


class ResponseCache:
    """In-process LRU + TTL exact-match response cache."""

    def __init__(self, max_entries: int = 256) -> None:
        self._max_entries = max_entries
        self._store: OrderedDict[str, CachedReply] = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.tokens_saved_cache = 0
        self.tokens_saved_compression = 0

    @staticmethod
    def build_key(model_id: str, turns: list[ChatTurn]) -> str:
        payload = json.dumps(
            {"m": model_id, "t": [(t.role, t.content) for t in turns]},
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> CachedReply | None:
        now = time.monotonic()
        item = self._store.get(key)
        if item is None:
            self.misses += 1
            return None
        if item.expires_at < now:
            del self._store[key]
            self.misses += 1
            return None
        self._store.move_to_end(key)
        self.hits += 1
        self.tokens_saved_cache += item.tokens_in + item.tokens_out
        return item

    def put(
        self,
        key: str,
        content: str,
        tokens_in: int,
        tokens_out: int,
        ttl_sec: int = 600,
    ) -> None:
        if not content or ttl_sec <= 0:
            return
        self._store[key] = CachedReply(
            content=content,
            tokens_in=max(0, tokens_in),
            tokens_out=max(0, tokens_out),
            expires_at=time.monotonic() + ttl_sec,
        )
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()

    def record_compression_saved(self, tokens: int) -> None:
        self.tokens_saved_compression += max(0, tokens)

    def stats(self) -> dict[str, int]:
        now = time.monotonic()
        expired = [k for k, v in self._store.items() if v.expires_at < now]
        for k in expired:
            del self._store[k]
        return {
            "entries": len(self._store),
            "hits": self.hits,
            "misses": self.misses,
            "tokens_saved_cache": self.tokens_saved_cache,
            "tokens_saved_compression": self.tokens_saved_compression,
        }


response_cache = ResponseCache()
