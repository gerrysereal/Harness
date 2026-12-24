import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import HTTPException, status
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import calculate_cost_usd, record_usage
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn, count_tokens, fit_context_budget
from app.chat.optimizer import (
    optimize_turns,
    response_cache,
    select_relevant_mcp_schemas,
    semantic_cache,
)
from app.chat.prompt import build_system_prompt
from app.chat.provider import (
    ChatProvider,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    OpenAICompatibleProvider,
    ReasoningDeltaEvent,
    ToolCallDeltaEvent,
)
from app.chat.router import (
    RouteDecision,
    build_fallback_chain,
    classify_prompt_tier,
    get_router_settings,
    model_health,
    pick_routed_model,
)
from app.chat.sse import format_sse
from app.chat.tool_parser import XmlToolStreamFilter, parse_text_tool_calls
from app.config import get_settings
from app.db import get_session_factory
from app.files.context import build_attached_file_context, load_attached_images
from app.models import Conversation, Message, ModelConfig
from app.models.user import utcnow
from app.rag.engine import RagHit, search_knowledge_base
from app.security.guard import (
    GuardFinding,
    guard_cooldown,
    inspect_text,
    log_guard_incident,
    parse_blocklist,
)
from app.tools.mcp_client import McpToolBinding, load_allowed_mcp_tools
from app.tools.runner import build_enabled_tool_schemas, execute_tool
from app.tools.settings import get_guard_settings, get_optimizer_settings, get_tool_flags

logger = logging.getLogger("harness.chat")
_default_provider = OpenAICompatibleProvider()


def get_chat_provider() -> ChatProvider:
    return _default_provider


async def resolve_model(
    db: AsyncSession,
    requested_id: str | None,
    fallback_id: str | None,
    *,
    user_id: uuid.UUID | None = None,
) -> ModelConfig:
    model, _, _ = await resolve_model_with_route(db, requested_id, fallback_id, user_id=user_id)
    return model


async def resolve_model_with_route(
    db: AsyncSession,
    requested_id: str | None,
    fallback_id: str | None,
    *,
    user_id: uuid.UUID | None = None,
    prompt_text: str = "",
    has_images: bool = False,
    effort: str = "medium",
) -> tuple[ModelConfig, RouteDecision | None, list[ModelConfig]]:
    owner_filter = (
        or_(ModelConfig.owner_user_id.is_(None), ModelConfig.owner_user_id == user_id)
        if user_id is not None
        else ModelConfig.owner_user_id.is_(None)
    )
    available = list(
        (
            await db.scalars(
                select(ModelConfig)
                .where(ModelConfig.enabled.is_(True), owner_filter)
                .order_by(ModelConfig.display_name.asc())
            )
        ).all()
    )
    target_id = requested_id or fallback_id
    if target_id and target_id != "auto":
        match = next((m for m in available if m.id == target_id), None)
        if match is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Selected model is unavailable"
            )
        router_cfg = await get_router_settings(db)
        return match, None, build_fallback_chain(match, available, router_cfg)

    if not available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No enabled models configured",
        )

    router_cfg = await get_router_settings(db)
    if target_id == "auto":
        decision = classify_prompt_tier(prompt_text, has_images=has_images, effort=effort)
        chosen = pick_routed_model(available, decision, router_cfg)
        chain = build_fallback_chain(chosen, available, router_cfg)
        return chosen, decision, chain

    chosen = available[0]
    return chosen, None, build_fallback_chain(chosen, available, router_cfg)


async def load_active_messages(
    db: AsyncSession, conv_id: uuid.UUID, user_id: uuid.UUID
) -> list[Message]:
    return list(
        (
            await db.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conv_id,
                    Message.user_id == user_id,
                    Message.is_active.is_(True),
                )
                .order_by(Message.created_at.asc())
            )
        ).all()
    )


def _stream_from_provider(
    provider: ChatProvider,
    model: ModelConfig,
    messages: list[ChatTurn],
    tools: list[dict[str, object]] | None = None,
    *,
    max_tokens_override: int | None = None,
    reasoning_effort: str | None = None,
) -> AsyncIterator[DeltaEvent | ReasoningDeltaEvent | ToolCallDeltaEvent | DoneEvent | ErrorEvent]:
    if isinstance(provider, OpenAICompatibleProvider):
        return provider.stream_chat(
            model=model,
            messages=messages,
            tools=tools,
            max_tokens_override=max_tokens_override,
            reasoning_effort=reasoning_effort,
        )
    return provider.stream_chat(model=model, messages=messages, tools=tools)


def _resolve_effort_limits(model: ModelConfig, effort: str, margin: int) -> tuple[int, int]:
    """Return (effective_context_limit, effective_max_output) for low/medium/high."""
    if effort == "low":
        max_out = min(model.max_output, 1536)
        ctx = min(model.context_limit, 4096 + max_out + margin)
        return ctx, max_out
    if effort == "high":
        max_out = min(8192, max(model.max_output, model.context_limit // 2))
        return model.context_limit, max_out
    return model.context_limit, model.max_output


async def generate_sse_reply(
    db: AsyncSession,
    conv: Conversation,
    user_id: uuid.UUID,
    model: ModelConfig,
    provider: ChatProvider,
    *,
    user_role: str = "user",
    bypass_cache: bool = False,
    effort: str = "medium",
    route_decision: RouteDecision | None = None,
    fallback_models: list[ModelConfig] | None = None,
    kb_collection_ids: list[str] | None = None,
) -> AsyncIterator[str]:
    settings = get_settings()
    guard_cfg = await get_guard_settings(db)
    opt_cfg = await get_optimizer_settings(db)
    router_cfg = await get_router_settings(db)
    blocklist_terms = parse_blocklist(guard_cfg.custom_blocklist)
    active_msgs = await load_active_messages(db, conv.id, user_id)
    guard_findings: list[GuardFinding] = []
    redacted_any = False
    turns: list[ChatTurn] = []
    last_user_idx = max(
        (i for i, msg in enumerate(active_msgs) if msg.role == "user"),
        default=-1,
    )
    # Inspect the latest user message first so cooldown & blocking reflect the current turn
    # and mark blocked messages inactive so they never poison subsequent turns in the chat.
    if last_user_idx >= 0:
        latest_m = active_msgs[last_user_idx]
        latest_rep = inspect_text(
            latest_m.content,
            direction="input",
            redact_secrets=guard_cfg.redact_secrets,
            redact_pii_id=guard_cfg.redact_pii_id,
            check_injection=guard_cfg.injection_mode != "off",
            block_injection=guard_cfg.injection_mode == "block",
            custom_blocklist=blocklist_terms,
        )
        if any(f.category == "prompt_injection" for f in latest_rep.findings):
            guard_cooldown.record_injection(
                user_id,
                threshold=guard_cfg.cooldown_threshold,
                cooldown_sec=guard_cfg.cooldown_sec,
            )
        if not latest_rep.allowed:
            latest_m.is_active = False
            await log_guard_incident(
                db,
                user_id=user_id,
                source="web",
                direction="input",
                action="block",
                findings=latest_rep.findings,
            )
            reason = (
                "konten diblokir kebijakan blocklist admin"
                if any(f.category == "policy" for f in latest_rep.findings)
                else "prompt injection terdeteksi"
            )
            yield format_sse(
                "guard",
                {"action": "block", "findings": [f.to_dict() for f in latest_rep.findings]},
            )
            yield format_sse(
                "error",
                {"message": f"Blocked by AI Guard: {reason}."},
            )
            return

    for idx, m in enumerate(active_msgs):
        if m.role == "user":
            rep = inspect_text(
                m.content,
                direction="input",
                redact_secrets=guard_cfg.redact_secrets,
                redact_pii_id=guard_cfg.redact_pii_id,
                check_injection=guard_cfg.injection_mode != "off",
                block_injection=False,
                custom_blocklist=(),
            )
            if rep.sanitized_text != m.content:
                redacted_any = True
            if idx == last_user_idx:
                guard_findings.extend(rep.findings)
            turns.append(ChatTurn(role=m.role, content=rep.sanitized_text))
        else:
            turns.append(ChatTurn(role=m.role, content=m.content))

    eff_ctx, eff_max_out = _resolve_effort_limits(model, effort, settings.context_margin_tokens)
    usable_budget = max(256, eff_ctx - eff_max_out - settings.context_margin_tokens)
    file_context, seen_files = await build_attached_file_context(
        db, conv.id, user_id, max_file_tokens=int(usable_budget * 0.4)
    )
    attached_images = await load_attached_images(db, conv.id, user_id)
    if file_context:
        doc_rep = inspect_text(
            file_context,
            direction="document",
            redact_secrets=guard_cfg.redact_secrets,
            redact_pii_id=guard_cfg.redact_pii_id,
            check_injection=guard_cfg.injection_mode != "off",
            block_injection=False,
        )
        if doc_rep.sanitized_text != file_context:
            redacted_any = True
        guard_findings.extend(doc_rep.findings)
        turns = [
            ChatTurn(role="user", content=f"Berkas terlampir:\n{doc_rep.sanitized_text}"),
            *turns,
        ]

    rag_hits: list[RagHit] = []
    if kb_collection_ids:
        raw_query = next((t.content for t in reversed(turns) if t.role == "user"), "")
        parsed_col_ids: list[uuid.UUID] | None = None
        if "all" not in kb_collection_ids:
            parsed_col_ids = []
            for raw_cid in kb_collection_ids:
                try:
                    parsed_col_ids.append(uuid.UUID(raw_cid))
                except ValueError:
                    continue
        if "all" in kb_collection_ids or parsed_col_ids:
            rag_ctx, rag_hits = await search_knowledge_base(
                db,
                user_id,
                raw_query,
                collection_ids=parsed_col_ids,
                top_k=4,
                max_tokens=min(1600, int(usable_budget * 0.35)),
            )
            if rag_ctx:
                turns = [ChatTurn(role="user", content=rag_ctx), *turns]

    if guard_findings:
        await log_guard_incident(
            db,
            user_id=user_id,
            source="web",
            direction="input",
            action="redact" if redacted_any else "warn",
            findings=guard_findings,
        )

    tokens_saved = 0
    if opt_cfg.compress_context:
        turns, tokens_saved = optimize_turns(turns, model.id)

    cached_summary = (
        conv.context_summary
        if conv.context_summary and conv.context_summary_upto_count > 0
        else None
    )
    budget = fit_context_budget(
        history=turns,
        context_limit=eff_ctx,
        max_output=eff_max_out,
        margin=settings.context_margin_tokens,
        system_prompt=build_system_prompt(model.display_name, model.id, effort=effort),
        model_id=model.id,
        cached_summary=cached_summary,
    )
    started = time.monotonic()
    chunks: list[str] = []
    prompt_tokens_final = budget.prompt_tokens
    completion_tokens: int | None = None
    cached_tokens_final = 0
    finished_ok = False
    had_error = False
    used_tools = False
    active_model = model
    fallback_from: str | None = None
    convo_turns = list(budget.messages)
    if attached_images:
        for i in range(len(convo_turns) - 1, -1, -1):
            if convo_turns[i].role == "user":
                convo_turns[i] = ChatTurn(
                    role=convo_turns[i].role,
                    content=convo_turns[i].content,
                    images=tuple(attached_images),
                )
                break
    tool_flags = await get_tool_flags(db)
    mcp_schemas: list[dict[str, object]] = []
    mcp_dispatch: dict[str, McpToolBinding] = {}
    latest_user_prompt = next((t.content for t in reversed(convo_turns) if t.role == "user"), "")
    if model.supports_tools:
        all_mcp_schemas, mcp_dispatch = await load_allowed_mcp_tools(db, user_role=user_role)
        if opt_cfg.compress_context:
            mcp_schemas, schema_saved = select_relevant_mcp_schemas(
                all_mcp_schemas, latest_user_prompt, model.id
            )
            tokens_saved += schema_saved
        else:
            mcp_schemas = all_mcp_schemas
    tools = (
        build_enabled_tool_schemas(tool_flags, has_files=bool(seen_files), mcp_schemas=mcp_schemas)
        if model.supports_tools
        else None
    )

    single_turn_advisory = sum(1 for t in turns if t.role == "user") == 1
    cache_eligible = (
        opt_cfg.response_cache
        and not seen_files
        and not attached_images
        and not rag_hits
        and not tools
        and model.temperature <= 0.4
    )
    namespace = json.dumps(
        [
            "web",
            str(user_id),
            user_role,
            str(model.updated_at),
            model.base_url,
            model.api_key_encrypted,
            model.effective_upstream_id,
            model.temperature,
            eff_max_out,
            repr(guard_cfg),
        ],
        separators=(",", ":"),
    )
    semantic_eligible = (
        opt_cfg.semantic_cache
        and single_turn_advisory
        and bool(convo_turns)
        and convo_turns[-1].role == "user"
    )
    semantic_namespace = (
        response_cache.build_key(model.id, convo_turns[:-1], effort=effort, namespace=namespace)
        if cache_eligible and semantic_eligible
        else ""
    )
    cache_key = (
        response_cache.build_key(model.id, convo_turns, effort=effort, namespace=namespace)
        if cache_eligible
        else ""
    )
    cached = response_cache.get(cache_key) if (cache_eligible and not bypass_cache) else None
    cache_hit_layer = "exact" if cached is not None else "none"
    if cached is None and cache_eligible and semantic_eligible and not bypass_cache:
        sem_reply, _sim = semantic_cache.lookup(
            model.id, effort, latest_user_prompt, namespace=semantic_namespace
        )
        if sem_reply is not None:
            cached = sem_reply
            cache_hit_layer = "semantic"

    def guard_output(text: str) -> str:
        if not guard_cfg.output_filter:
            return text
        return inspect_text(
            text,
            direction="output",
            redact_secrets=guard_cfg.redact_secrets,
            redact_pii_id=guard_cfg.redact_pii_id,
            check_injection=False,
        ).sanitized_text

    if cached is not None:
        cached_content = guard_output(cached.content)
        total_saved_hit = cached.tokens_in + cached.tokens_out + tokens_saved
        yield format_sse(
            "meta",
            {
                "model_id": model.id,
                "prompt_tokens": budget.prompt_tokens,
                "budget_tokens": budget.budget_tokens,
                "dropped_turns": budget.dropped_turns,
                "summarized": budget.summarized,
                "cache_hit": True,
                "cache_layer": cache_hit_layer,
                "tokens_saved": total_saved_hit,
                "routed_tier": route_decision.tier if route_decision else None,
                "routed_reason": route_decision.reason if route_decision else None,
            },
        )
        if guard_findings:
            yield format_sse(
                "guard",
                {
                    "action": "redact" if redacted_any else "warn",
                    "findings": [f.to_dict() for f in guard_findings],
                },
            )
        yield format_sse("delta", {"content": cached_content})
        latency_ms = int((time.monotonic() - started) * 1000)
        cached_msg = Message(
            conversation_id=conv.id,
            user_id=user_id,
            role="assistant",
            content=cached_content,
            token_count=cached.tokens_out,
            model_id=model.id,
        )
        conv.updated_at = utcnow()
        db.add(cached_msg)
        await db.commit()
        await db.refresh(cached_msg)
        await record_usage(
            db,
            user_id=user_id,
            conversation_id=conv.id,
            model_id=model.id,
            tokens_in=0,
            tokens_out=0,
            tokens_saved=total_saved_hit,
            cost_usd=0.0,
            cache_layer=cache_hit_layer,
            latency_ms=latency_ms,
            status_label="cache_hit",
        )
        yield format_sse(
            "done",
            {
                "message_id": str(cached_msg.id),
                "model_id": model.id,
                "token_count": cached.tokens_out,
                "tokens_in": 0,
                "tokens_out": 0,
                "tokens_saved": total_saved_hit,
                "cost_usd": 0.0,
                "latency_ms": latency_ms,
                "cache_hit": True,
                "cache_layer": cache_hit_layer,
            },
        )
        return

    # Detach loaded ORM instances (model, fallback models, MCP servers) and release
    # the read transaction before long upstream LLM streaming.
    conv_id = conv.id
    attempt_models = list(fallback_models) if fallback_models else [model]
    if attempt_models[0].id != model.id:
        attempt_models = [model, *[m for m in attempt_models if m.id != model.id]]
    new_context_summary = budget.summary_text if budget.dropped_turns > 0 else None
    new_context_dropped = budget.dropped_turns
    db.expunge_all()
    await db.rollback()

    # Busy-queue auto-spillover: if primary model is busy (would queue) and a healthy idle
    # fallback exists, switch immediately so users don't get stuck behind another user's turn.
    fallback_reason: str | None = None
    if (
        router_cfg.queue_spillover
        and len(attempt_models) > 1
        and model_queue.is_busy(active_model.id, active_model.concurrency_limit)
    ):
        idle_backup = next(
            (
                cand
                for cand in attempt_models[1:]
                if model_health.is_healthy(cand.id)
                and not model_queue.is_busy(cand.id, cand.concurrency_limit)
            ),
            None,
        )
        if idle_backup is not None:
            fallback_from = active_model.id
            fallback_reason = "antrean penuh"
            active_model = idle_backup
            attempt_models = [
                idle_backup,
                *[m for m in attempt_models if m.id != idle_backup.id],
            ]

    ticket = model_queue.enqueue(active_model.id, active_model.concurrency_limit)
    try:
        async for pos in ticket.wait_positions():
            yield format_sse("queued", {"position": pos, "model_id": active_model.id})
        yield format_sse(
            "meta",
            {
                "model_id": active_model.id,
                "prompt_tokens": budget.prompt_tokens,
                "budget_tokens": budget.budget_tokens,
                "dropped_turns": budget.dropped_turns,
                "summarized": budget.summarized,
                "cache_hit": False,
                "cache_layer": "none",
                "tokens_saved": tokens_saved,
                "routed_tier": route_decision.tier if route_decision else None,
                "routed_reason": route_decision.reason if route_decision else None,
                "fallback_from": fallback_from,
                "fallback_reason": fallback_reason,
            },
        )
        if seen_files:
            yield format_sse("context_files", {"files": [s.to_dict() for s in seen_files]})
        if rag_hits:
            yield format_sse("rag_sources", {"sources": [h.to_dict() for h in rag_hits]})
        if guard_findings:
            yield format_sse(
                "guard",
                {
                    "action": "redact" if redacted_any else "warn",
                    "findings": [f.to_dict() for f in guard_findings],
                },
            )

        valid_tool_names: set[str] | None = (
            {
                str(t["function"]["name"])
                for t in tools
                if isinstance(t.get("function"), dict) and t["function"].get("name")
            }
            if tools
            else None
        )

        last_round_called_tools = False
        for _round in range(2):
            last_round_called_tools = False
            pending_calls: dict[int, dict[str, str]] = {}
            round_deltas: list[str] = []
            round_reasoning: list[str] = []
            xml_filter = XmlToolStreamFilter() if tools else None
            has_xml_calls = False

            stream_candidates = attempt_models if (_round == 0 and not chunks) else [active_model]
            stream_failed_msg: str | None = None
            for cand_idx, cand_model in enumerate(stream_candidates):
                stream_failed_msg = None
                round_reasoning.clear()
                if cand_idx > 0:
                    fallback_from = active_model.id
                    active_model = cand_model
                    yield format_sse(
                        "meta",
                        {
                            "model_id": active_model.id,
                            "prompt_tokens": budget.prompt_tokens,
                            "budget_tokens": budget.budget_tokens,
                            "dropped_turns": budget.dropped_turns,
                            "summarized": budget.summarized,
                            "cache_hit": False,
                            "cache_layer": "none",
                            "tokens_saved": tokens_saved,
                            "fallback_from": fallback_from,
                        },
                    )
                async for ev in _stream_from_provider(
                    provider,
                    active_model,
                    convo_turns,
                    tools if active_model.supports_tools else None,
                    max_tokens_override=eff_max_out,
                    reasoning_effort=effort,
                ):
                    if isinstance(ev, ReasoningDeltaEvent):
                        round_reasoning.append(ev.content)
                        if not guard_cfg.output_filter:
                            yield format_sse("reasoning", {"content": ev.content})
                    elif isinstance(ev, DeltaEvent):
                        safe_out = xml_filter.feed(ev.content) if xml_filter else ev.content
                        if safe_out:
                            round_deltas.append(safe_out)
                            chunks.append(safe_out)
                            if not guard_cfg.output_filter:
                                yield format_sse("delta", {"content": safe_out})
                    elif isinstance(ev, ToolCallDeltaEvent):
                        entry = pending_calls.setdefault(
                            ev.index, {"id": ev.call_id or "", "name": "", "args": ""}
                        )
                        if ev.call_id:
                            entry["id"] = ev.call_id
                        if ev.name:
                            entry["name"] = ev.name
                        entry["args"] += ev.arguments_delta
                        yield format_sse(
                            "tool_call",
                            {
                                "index": ev.index,
                                "id": entry["id"] or None,
                                "name": entry["name"] or None,
                                "arguments_delta": ""
                                if guard_cfg.output_filter
                                else ev.arguments_delta,
                            },
                        )
                    elif isinstance(ev, ErrorEvent):
                        stream_failed_msg = ev.message
                        break
                    elif isinstance(ev, DoneEvent):
                        if ev.prompt_tokens is not None:
                            prompt_tokens_final = ev.prompt_tokens
                        if ev.completion_tokens is not None:
                            completion_tokens = ev.completion_tokens
                        if ev.cached_tokens is not None and ev.cached_tokens > 0:
                            cached_tokens_final = ev.cached_tokens

                # Detect silent empty upstream response (0 text, 0 tool calls, 0 XML).
                if (
                    stream_failed_msg is None
                    and not round_deltas
                    and not pending_calls
                    and (xml_filter is None or not xml_filter.has_buffered_content())
                ):
                    if round_reasoning:
                        # Preserve reasoning if model ran out of output tokens while thinking
                        fallback_note = (
                            "> *(Model berhenti saat proses berpikir sebelum menulis jawaban "
                            "akhir. Coba naikkan Effort ke High atau klik Lanjutkan.)*\n\n"
                            + "".join(round_reasoning)
                        )
                        round_deltas.append(fallback_note)
                        chunks.append(fallback_note)
                        if not guard_cfg.output_filter:
                            yield format_sse("delta", {"content": fallback_note})
                        break
                    stream_failed_msg = (
                        f"Model '{active_model.display_name}' tidak mengembalikan jawaban "
                        "(timeout atau respons kosong dari upstream)."
                    )
                if stream_failed_msg is None:
                    model_health.record_success(
                        active_model.id, int((time.monotonic() - started) * 1000)
                    )
                    break
                model_health.record_failure(active_model.id, stream_failed_msg)
                # Only retry next fallback if nothing has been emitted yet
                if chunks or pending_calls:
                    break
            if stream_failed_msg is not None:
                had_error = True
                yield format_sse("error", {"message": guard_output(stream_failed_msg)})
                return

            if xml_filter is not None:
                safe_tail, suppressed_xml = xml_filter.flush()
                if safe_tail:
                    round_deltas.append(safe_tail)
                    chunks.append(safe_tail)
                    if not guard_cfg.output_filter:
                        yield format_sse("delta", {"content": safe_tail})
                if suppressed_xml:
                    parsed_calls, clean_text = parse_text_tool_calls(
                        suppressed_xml, valid_names=valid_tool_names
                    )
                    if parsed_calls:
                        has_xml_calls = True
                        for idx, pc in enumerate(parsed_calls):
                            pending_calls[idx] = {
                                "id": f"xml_call_{idx}",
                                "name": pc.name,
                                "args": pc.arguments_json,
                            }
                            yield format_sse(
                                "tool_call",
                                {
                                    "index": idx,
                                    "id": f"xml_call_{idx}",
                                    "name": pc.name,
                                    "arguments_delta": guard_output(pc.arguments_json),
                                },
                            )
                        if clean_text:
                            chunks.append(clean_text)
                            if not guard_cfg.output_filter:
                                yield format_sse("delta", {"content": clean_text})
                    else:
                        round_deltas.append(suppressed_xml)
                        chunks.append(suppressed_xml)
                        if not guard_cfg.output_filter:
                            yield format_sse("delta", {"content": suppressed_xml})

            if not pending_calls or (round_deltas and not has_xml_calls):
                break
            if chunks:
                chunks.append("\n\n")
                if not guard_cfg.output_filter:
                    yield format_sse("delta", {"content": "\n\n"})
            for idx in sorted(pending_calls):
                used_tools = True
                last_round_called_tools = True
                call = pending_calls[idx]
                out, tool_seen = await execute_tool(
                    db,
                    user_id,
                    conv_id,
                    call["name"],
                    call["args"],
                    tool_flags,
                    mcp_dispatch=mcp_dispatch,
                    actor_role=user_role,
                    use_tool_cache=opt_cfg.tool_cache,
                )
                binding = mcp_dispatch.get(call["name"])
                yield format_sse(
                    "tool_result",
                    {
                        "name": call["name"],
                        "server": binding.server.name if binding else "built-in",
                        "tool": binding.tool_name if binding else call["name"],
                        "seen": [s.to_dict() for s in tool_seen],
                    },
                )
                convo_turns.append(
                    ChatTurn(
                        role="user",
                        content=(
                            f"Hasil alat {call['name']}:\n{out}\n\n"
                            "Jawab pertanyaan pengguna secara jelas dari hasil alat di atas. "
                            "Jangan ulangi tag <function=...> atau <tool_call>."
                        ),
                    )
                )

        # Guarantee a final plain-text synthesis turn if the last round ended on tool calls.
        if last_round_called_tools and not had_error:
            convo_turns.append(
                ChatTurn(
                    role="user",
                    content=(
                        "Semua data dari alat sudah dikumpulkan di atas. "
                        "Sekarang tulis ringkasan jawaban lengkap untuk pengguna "
                        "tanpa memanggil alat lagi."
                    ),
                )
            )
            async for ev in _stream_from_provider(
                provider,
                active_model,
                convo_turns,
                None,
                max_tokens_override=eff_max_out,
                reasoning_effort=effort,
            ):
                if isinstance(ev, ReasoningDeltaEvent):
                    if not guard_cfg.output_filter:
                        yield format_sse("reasoning", {"content": ev.content})
                elif isinstance(ev, DeltaEvent):
                    chunks.append(ev.content)
                    if not guard_cfg.output_filter:
                        yield format_sse("delta", {"content": ev.content})
                elif isinstance(ev, ErrorEvent):
                    had_error = True
                    yield format_sse("error", {"message": guard_output(ev.message)})
                    return
                elif isinstance(ev, DoneEvent):
                    if ev.prompt_tokens is not None:
                        prompt_tokens_final = ev.prompt_tokens
                    if ev.completion_tokens is not None:
                        completion_tokens = ev.completion_tokens
                    if ev.cached_tokens is not None and ev.cached_tokens > 0:
                        cached_tokens_final = ev.cached_tokens
        if guard_cfg.output_filter and chunks:
            yield format_sse("delta", {"content": guard_output("".join(chunks))})
        finished_ok = True
    finally:
        ticket.release()
        latency_ms = int((time.monotonic() - started) * 1000)
        full_text = "".join(chunks)
        if full_text and guard_cfg.output_filter:
            out_rep = inspect_text(
                full_text,
                direction="output",
                redact_secrets=guard_cfg.redact_secrets,
                redact_pii_id=guard_cfg.redact_pii_id,
                check_injection=False,
            )
            full_text = out_rep.sanitized_text
        if completion_tokens is not None:
            tokens_out = completion_tokens
        else:
            tokens_out = count_tokens(full_text, active_model.id)
        if cached_tokens_final > 0:
            response_cache.record_provider_cached(cached_tokens_final)
        cost_usd = calculate_cost_usd(
            active_model, prompt_tokens_final, cached_tokens_final, tokens_out
        )
        final_cache_layer = "provider" if cached_tokens_final > 0 else "none"
        status_label = "ok" if finished_ok else ("error" if had_error else "cancelled")
        assistant_msg_id: uuid.UUID | None = None

        async def _persist_reply(session: AsyncSession) -> uuid.UUID | None:
            saved_id: uuid.UUID | None = None
            if full_text:
                msg = Message(
                    conversation_id=conv_id,
                    user_id=user_id,
                    role="assistant",
                    content=full_text,
                    token_count=tokens_out,
                    model_id=active_model.id,
                )
                session.add(msg)
                conv_vals: dict[str, object] = {"updated_at": utcnow()}
                if new_context_summary:
                    conv_vals["context_summary"] = new_context_summary
                    conv_vals["context_summary_upto_count"] = new_context_dropped
                await session.execute(
                    update(Conversation).where(Conversation.id == conv_id).values(**conv_vals)
                )
                await session.commit()
                saved_id = msg.id
            if ticket.granted:
                await record_usage(
                    session,
                    user_id=user_id,
                    conversation_id=conv_id,
                    model_id=active_model.id,
                    tokens_in=prompt_tokens_final,
                    tokens_out=tokens_out,
                    cached_tokens=cached_tokens_final,
                    tokens_saved=tokens_saved,
                    cost_usd=cost_usd,
                    cache_layer=final_cache_layer,
                    latency_ms=latency_ms,
                    status_label=status_label,
                )
            return saved_id

        try:
            assistant_msg_id = await asyncio.shield(_persist_reply(db))
        except Exception as exc:
            logger.warning("Primary DB session commit failed (%s), retrying fresh session", exc)
            try:
                async with get_session_factory()() as fresh_db:
                    assistant_msg_id = await asyncio.shield(_persist_reply(fresh_db))
            except Exception as exc2:
                logger.error("Fresh DB session commit failed: %s", exc2)

        if (
            finished_ok
            and full_text
            and cache_eligible
            and not used_tools
            and active_model.id == model.id
        ):
            response_cache.put(
                cache_key,
                full_text,
                prompt_tokens_final,
                tokens_out,
                ttl_sec=opt_cfg.cache_ttl_sec,
            )
            if semantic_eligible:
                semantic_cache.put(
                    active_model.id,
                    effort,
                    latest_user_prompt,
                    full_text,
                    prompt_tokens_final,
                    tokens_out,
                    ttl_sec=opt_cfg.cache_ttl_sec,
                    namespace=semantic_namespace,
                )
        if finished_ok:
            yield format_sse(
                "done",
                {
                    "message_id": str(assistant_msg_id) if assistant_msg_id else None,
                    "model_id": active_model.id,
                    "token_count": tokens_out,
                    "tokens_in": prompt_tokens_final,
                    "tokens_out": tokens_out,
                    "cached_tokens": cached_tokens_final,
                    "tokens_saved": tokens_saved,
                    "cost_usd": cost_usd,
                    "latency_ms": latency_ms,
                    "cache_hit": False,
                    "cache_layer": final_cache_layer,
                },
            )
