import re
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ModelConfig, ModelProvider
from app.models.user import utcnow
from app.security.crypto import decrypt_secret
from app.security.public_http import PublicOnlyTransport

_SKIP_PATTERNS = (
    "embed",
    "whisper",
    "tts-",
    "dall-e",
    "moderation",
    "rerank",
    "bge-",
    "nomic-embed",
    "mxbai-embed",
    "text-embedding",
)


@dataclass(frozen=True)
class DiscoveredModel:
    id: str
    display_name: str
    context_limit: int
    max_output: int
    supports_tools: bool


@dataclass(frozen=True)
class SyncResult:
    synced: int
    added: int
    updated: int
    disabled: int
    error: str | None = None


def normalize_v1_base(base_url: str) -> str:
    clean = base_url.strip().rstrip("/")
    if not clean.endswith("/v1"):
        return f"{clean}/v1"
    return clean


def _ollama_root(base_url: str) -> str:
    clean = base_url.strip().rstrip("/")
    return clean[:-3] if clean.endswith("/v1") else clean


def _is_non_chat_model(model_id: str) -> bool:
    low = model_id.lower()
    return any(tok in low for tok in _SKIP_PATTERNS)


def _pretty_name(model_id: str) -> str:
    tail = model_id.split("/")[-1]
    parts = re.split(r"[:_-]+", tail)
    formatted: list[str] = []
    for p in parts:
        if not p:
            continue
        if re.fullmatch(r"\d+(\.\d+)?[bm]", p.lower()):
            formatted.append(p.upper())
        else:
            formatted.append(p.capitalize())
    return " ".join(formatted) or model_id


def _extract_ctx(item: dict[str, Any], default: int = 16384) -> int:
    for key in ("context_length", "context_window", "max_context_length", "max_model_len"):
        val = item.get(key)
        if isinstance(val, int) and val >= 512:
            return val
    return default


async def _try_ollama_discovery(
    client: httpx.AsyncClient, root: str, headers: dict[str, str]
) -> list[DiscoveredModel] | None:
    try:
        tags_resp = await client.get(f"{root}/api/tags", headers=headers)
    except httpx.HTTPError:
        return None
    if tags_resp.status_code != 200:
        return None
    try:
        tags_data = tags_resp.json()
    except ValueError:
        return None
    models_raw = tags_data.get("models") if isinstance(tags_data, dict) else None
    if not isinstance(models_raw, list):
        return None

    # Read actual loaded context_length from /api/ps so we never overflow Ollama's real num_ctx
    ps_ctx: dict[str, int] = {}
    try:
        ps_resp = await client.get(f"{root}/api/ps", headers=headers)
        if ps_resp.status_code == 200:
            ps_data = ps_resp.json()
            for entry in ps_data.get("models") or []:
                if isinstance(entry, dict) and entry.get("name") and entry.get("context_length"):
                    ps_ctx[str(entry["name"])] = int(entry["context_length"])
    except (httpx.HTTPError, ValueError):
        pass

    discovered: list[DiscoveredModel] = []
    for item in models_raw:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("name") or item.get("model") or "").strip()
        if not mid or _is_non_chat_model(mid):
            continue
        caps = [str(c).lower() for c in (item.get("capabilities") or [])]
        if "embedding" in caps and "completion" not in caps:
            continue
        raw_details = item.get("details")
        details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
        if mid in ps_ctx:
            ctx = ps_ctx[mid]
        else:
            raw_ctx = _extract_ctx(details, default=8192)
            ctx = min(raw_ctx, 32768)
        supports_tools = "tools" in caps
        max_out = min(4096, max(1024, ctx // 4))
        discovered.append(
            DiscoveredModel(
                id=mid,
                display_name=_pretty_name(mid),
                context_limit=ctx,
                max_output=max_out,
                supports_tools=supports_tools,
            )
        )
    return discovered


async def discover_provider_models(
    base_url: str,
    api_key: str = "",
    kind: str = "auto",
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    public_only: bool = False,
) -> list[DiscoveredModel]:
    headers = {"Authorization": f"Bearer {api_key.strip()}"} if api_key.strip() else {}
    timeout = httpx.Timeout(20.0)
    async with httpx.AsyncClient(
        timeout=timeout,
        transport=transport or (PublicOnlyTransport(https_only=True) if public_only else None),
        follow_redirects=False,
        trust_env=not public_only,
    ) as client:
        if kind in ("auto", "ollama"):
            ollama_models = await _try_ollama_discovery(client, _ollama_root(base_url), headers)
            if ollama_models is not None:
                return ollama_models

        v1 = normalize_v1_base(base_url)
        resp = await client.get(f"{v1}/models", headers=headers)
        if resp.status_code >= 400:
            raise ValueError(f"Provider returned HTTP {resp.status_code}")
        data = resp.json()
        items = data.get("data", []) if isinstance(data, dict) else []
        found: list[DiscoveredModel] = []
        seen_ids: set[str] = set()
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mid = str(item["id"]).strip()
            if not mid or mid in seen_ids or _is_non_chat_model(mid):
                continue
            seen_ids.add(mid)
            ctx = _extract_ctx(item, default=16384)
            params = item.get("supported_parameters") or []
            supports_tools = "tools" in params if isinstance(params, list) and params else True
            display = str(item.get("name") or _pretty_name(mid))[:155]
            found.append(
                DiscoveredModel(
                    id=mid,
                    display_name=display,
                    context_limit=ctx,
                    max_output=min(4096, max(1024, ctx // 4)),
                    supports_tools=supports_tools,
                )
            )
        return sorted(found, key=lambda m: m.display_name.lower())


async def sync_provider_models(
    db: AsyncSession,
    provider: ModelProvider,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SyncResult:
    try:
        api_key = decrypt_secret(provider.api_key_encrypted)
        discovered = await discover_provider_models(
            base_url=provider.base_url,
            api_key=api_key,
            kind=provider.kind,
            transport=transport,
        )
    except (httpx.HTTPError, ValueError) as exc:
        provider.last_error = str(exc)[:300]
        await db.commit()
        return SyncResult(synced=0, added=0, updated=0, disabled=0, error=provider.last_error)

    from app.routes.my_models import detect_model_group

    v1_url = normalize_v1_base(provider.base_url)
    existing_rows = (
        await db.scalars(select(ModelConfig).where(ModelConfig.provider_id == provider.id))
    ).all()
    existing_by_id = {m.id: m for m in existing_rows}
    found_ids: set[str] = set()
    distinct_groups = {detect_model_group(dm.id) for dm in discovered}
    use_subgroups = len(distinct_groups) > 1
    added = 0
    updated = 0

    for dm in discovered:
        found_ids.add(dm.id)
        group_label = (
            f"{provider.name} · {detect_model_group(dm.id)}" if use_subgroups else provider.name
        )[:120]
        row = existing_by_id.get(dm.id) or await db.get(ModelConfig, dm.id)
        if row is None:
            db.add(
                ModelConfig(
                    id=dm.id,
                    display_name=dm.display_name,
                    base_url=v1_url,
                    api_key_encrypted=provider.api_key_encrypted,
                    provider_id=provider.id,
                    provider_name=group_label,
                    context_limit=dm.context_limit,
                    max_output=dm.max_output,
                    temperature=0.3,
                    supports_tools=dm.supports_tools,
                    concurrency_limit=provider.default_concurrency,
                    enabled=provider.enabled,
                )
            )
            added += 1
        else:
            row.base_url = v1_url
            row.api_key_encrypted = provider.api_key_encrypted
            row.provider_id = provider.id
            row.provider_name = group_label
            row.context_limit = dm.context_limit
            row.supports_tools = dm.supports_tools
            updated += 1

    disabled = 0
    for old_id, row in existing_by_id.items():
        if old_id not in found_ids and row.enabled:
            row.enabled = False
            disabled += 1

    provider.last_synced_at = utcnow()
    provider.last_error = None
    await db.commit()
    return SyncResult(
        synced=len(discovered), added=added, updated=updated, disabled=disabled, error=None
    )
