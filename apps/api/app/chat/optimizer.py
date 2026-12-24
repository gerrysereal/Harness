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
import math
import re
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, replace

from app.chat.budget import ChatTurn, count_tokens
from app.config import get_settings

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


def compress_tool_output(text: str, max_chars: int = 5000, *, track_savings: bool = True) -> str:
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
        if t.role in ("system", "tool") or t.tool_calls:
            optimized.append(t)
            continue
        comp = compress_text_deterministic(t.content, max_chars=max_chars_per_turn)
        if len(comp) < len(t.content):
            before = count_tokens(t.content, model_id)
            after = count_tokens(comp, model_id)
            saved += max(0, before - after)
        optimized.append(replace(t, content=comp))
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
        self.provider_cached_tokens = 0

    @staticmethod
    def build_key(
        model_id: str, turns: list[ChatTurn], effort: str = "medium", *, namespace: str = ""
    ) -> str:
        payload = json.dumps(
            {
                "n": namespace,
                "m": model_id,
                "e": effort,
                "t": [(t.role, t.content, t.images) for t in turns],
            },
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
        if not content or len(content) > 32_768 or ttl_sec <= 0:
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

    def record_provider_cached(self, tokens: int) -> None:
        self.provider_cached_tokens += max(0, tokens)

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
            "provider_cached_tokens": self.provider_cached_tokens,
            "semantic_hits": semantic_cache.hits,
            "semantic_entries": len(semantic_cache._store),
            "tool_cache_hits": tool_result_cache.hits,
            "tool_cache_entries": len(tool_result_cache._store),
        }


_NORM_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _vectorize_text(text: str) -> tuple[Counter[str], float]:
    norm = " ".join(_NORM_TOKEN_RE.findall((text or "").lower()))
    if not norm:
        return Counter(), 0.0
    feats: Counter[str] = Counter()
    for word in norm.split():
        feats[f"w:{word}"] += 2
    compact = norm.replace(" ", "_")
    for i in range(max(0, len(compact) - 2)):
        feats[f"g:{compact[i : i + 3]}"] += 1
    mag = math.sqrt(sum(v * v for v in feats.values()))
    return feats, mag


def _cosine(a: Counter[str], norm_a: float, b: Counter[str], norm_b: float) -> float:
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    dot = sum(v * large.get(k, 0) for k, v in small.items())
    return dot / (norm_a * norm_b)


@dataclass
class _SemanticEntry:
    scope: str
    vec: Counter[str]
    norm: float
    reply: CachedReply


class SemanticCache:
    """Lightweight TF-IDF / char-trigram cosine cache (< 2 ms, zero ML RAM overhead)."""

    def __init__(self, max_entries: int = 192, threshold: float = 0.86) -> None:
        self._max_entries = max_entries
        self._threshold = threshold
        self._store: OrderedDict[str, _SemanticEntry] = OrderedDict()
        self.hits = 0

    def lookup(
        self, model_id: str, effort: str, prompt_text: str, *, namespace: str = ""
    ) -> tuple[CachedReply | None, float]:
        if not 12 <= len(prompt_text.strip()) <= 4096:
            return None, 0.0
        now = time.monotonic()
        scope = json.dumps([namespace, model_id, effort], separators=(",", ":"))
        q_vec, q_norm = _vectorize_text(prompt_text)
        if q_norm <= 0.0:
            return None, 0.0
        best_key: str | None = None
        best_score = 0.0
        expired: list[str] = []
        for k, entry in self._store.items():
            if entry.reply.expires_at < now:
                expired.append(k)
                continue
            if entry.scope != scope:
                continue
            score = _cosine(q_vec, q_norm, entry.vec, entry.norm)
            if score >= self._threshold and score > best_score:
                best_score = score
                best_key = k
        for k in expired:
            del self._store[k]
        if best_key is None:
            return None, 0.0
        matched = self._store[best_key]
        self._store.move_to_end(best_key)
        self.hits += 1
        response_cache.tokens_saved_cache += matched.reply.tokens_in + matched.reply.tokens_out
        return matched.reply, best_score

    def put(
        self,
        model_id: str,
        effort: str,
        prompt_text: str,
        content: str,
        tokens_in: int,
        tokens_out: int,
        ttl_sec: int = 600,
        *,
        namespace: str = "",
    ) -> None:
        if (
            not 12 <= len(prompt_text.strip()) <= 4096
            or not content
            or len(content) > 32_768
            or ttl_sec <= 0
        ):
            return
        vec, norm = _vectorize_text(prompt_text)
        if norm <= 0.0:
            return
        scope = json.dumps([namespace, model_id, effort], separators=(",", ":"))
        key = hashlib.sha256(f"{scope}:{prompt_text.strip().lower()}".encode()).hexdigest()
        self._store[key] = _SemanticEntry(
            scope=scope,
            vec=vec,
            norm=norm,
            reply=CachedReply(
                content=content,
                tokens_in=max(0, tokens_in),
                tokens_out=max(0, tokens_out),
                expires_at=time.monotonic() + ttl_sec,
            ),
        )
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()


@dataclass
class _ToolCacheEntry:
    output: str
    expires_at: float


class ToolResultCache:
    """In-process LRU + TTL cache for read-only MCP tool outputs."""

    CACHEABLE_TOOLS: frozenset[str] = frozenset(
        {
            "validate_sql_schema",
            "audit_web_target",
            "probe_web_endpoint",
            "list_repo_files",
            "search_repo_code",
            "read_repo_file",
            "audit_github_repo",
        }
    )

    def __init__(self, max_entries: int = 128) -> None:
        self._max_entries = max_entries
        self._store: OrderedDict[str, _ToolCacheEntry] = OrderedDict()
        self.hits = 0

    @staticmethod
    def build_key(
        server_id: str, tool_name: str, arguments: dict[str, object], *, namespace: str = ""
    ) -> str:
        raw = json.dumps(
            {"n": namespace, "s": server_id, "t": tool_name, "a": arguments},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str) -> str | None:
        now = time.monotonic()
        item = self._store.get(key)
        if item is None:
            return None
        if item.expires_at < now:
            del self._store[key]
            return None
        self._store.move_to_end(key)
        self.hits += 1
        return item.output

    def put(self, key: str, output: str, ttl_sec: int = 300) -> None:
        if not output or ttl_sec <= 0:
            return
        self._store[key] = _ToolCacheEntry(output=output, expires_at=time.monotonic() + ttl_sec)
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()


_settings = get_settings()
response_cache = ResponseCache(max_entries=max(1, _settings.response_cache_entries))
semantic_cache = SemanticCache(max_entries=max(1, _settings.semantic_cache_entries))
tool_result_cache = ToolResultCache(max_entries=max(1, _settings.tool_cache_entries))
