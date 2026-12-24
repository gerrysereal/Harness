"""Agent Orchestration Engine: bounded Plan -> Execute -> Verify workflow.

Opt-in per message (`agent_mode=True`). Uses hard step caps (max 3 subtasks),
per-subtask token caps, AI Guard protection, KB RAG grounding, and full
cost/token accounting across all phases with zero shell execution.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import calculate_cost_usd, record_usage
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn, count_tokens, fit_context_budget
from app.chat.optimizer import optimize_turns, response_cache
from app.chat.prompt import build_system_prompt
from app.chat.provider import (
    ChatProvider,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    OpenAICompatibleProvider,
    ReasoningDeltaEvent,
)
from app.chat.router import RouteDecision
from app.chat.sse import format_sse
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
from app.tools.settings import get_guard_settings, get_optimizer_settings

logger = logging.getLogger("harness.agent")

MAX_SUBTASKS = 3
PLAN_MAX_TOKENS = 280
SUBTASK_MAX_TOKENS = 640


@dataclass(frozen=True)
class _PhaseResult:
    text: str
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    latency_ms: int
    error: str | None = None


def parse_plan_steps(raw_plan: str, fallback_goal: str) -> list[str]:
    """Parse 1..MAX_SUBTASKS concise steps from planner output (JSON or numbered list)."""
    cleaned = raw_plan.strip()
    # Try JSON array extraction first
    match = re.search(r"\[[\s\S]*\]", cleaned)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list):
                steps = [str(s).strip() for s in parsed if str(s).strip()]
                if steps:
                    return steps[:MAX_SUBTASKS]
        except json.JSONDecodeError:
            pass

    # Fallback: numbered / bullet lines
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        m = re.match(r"^\s*(?:\d+[.)]|[-*•])\s+(.+)$", raw_line.strip())
        if m:
            step = m.group(1).strip()
            if len(step) >= 4:
                lines.append(step[:240])
        if len(lines) >= MAX_SUBTASKS:
            break
    if lines:
        return lines[:MAX_SUBTASKS]
    short_goal = fallback_goal.strip().splitlines()[0][:180]
    return [
        f"Analisis inti masalah dan kebutuhan dari: {short_goal}",
        f"Susun solusi teknis terperinci dan langkah implementasi untuk: {short_goal}",
    ]


async def _collect_phase(
    provider: ChatProvider,
    model: ModelConfig,
    turns: list[ChatTurn],
    *,
    max_tokens: int,
    effort: str,
) -> _PhaseResult:
    started = time.monotonic()
    chunks: list[str] = []
    t_in = sum(count_tokens(t.content, model.id) for t in turns)
    t_out: int | None = None
    cached_tok = 0
    stream = (
        provider.stream_chat(
            model=model,
            messages=turns,
            tools=None,
            max_tokens_override=max_tokens,
            reasoning_effort=effort,
        )
        if isinstance(provider, OpenAICompatibleProvider)
        else provider.stream_chat(model=model, messages=turns, tools=None)
    )
    async for ev in stream:
        if isinstance(ev, DeltaEvent):
            chunks.append(ev.content)
        elif isinstance(ev, ErrorEvent):
            return _PhaseResult(
                text="",
                tokens_in=t_in,
                tokens_out=0,
                cached_tokens=0,
                latency_ms=int((time.monotonic() - started) * 1000),
                error=ev.message,
            )
        elif isinstance(ev, DoneEvent):
            if ev.prompt_tokens is not None:
                t_in = ev.prompt_tokens
            if ev.completion_tokens is not None:
                t_out = ev.completion_tokens
            if ev.cached_tokens is not None and ev.cached_tokens > 0:
                cached_tok = ev.cached_tokens
    text = "".join(chunks).strip()
    out_final = t_out if t_out is not None else count_tokens(text, model.id)
    return _PhaseResult(
        text=text,
        tokens_in=t_in,
        tokens_out=out_final,
        cached_tokens=cached_tok,
        latency_ms=int((time.monotonic() - started) * 1000),
    )


async def generate_agent_sse_reply(
    db: AsyncSession,
    conv: Conversation,
    user_id: uuid.UUID,
    model: ModelConfig,
    provider: ChatProvider,
    *,
    effort: str = "medium",
    route_decision: RouteDecision | None = None,
    kb_collection_ids: list[str] | None = None,
) -> AsyncIterator[str]:
    """Run Plan -> Execute (1..3 steps) -> Verify & Stream final verified answer."""
    from app.chat.service import load_active_messages

    settings = get_settings()
    guard_cfg = await get_guard_settings(db)
    opt_cfg = await get_optimizer_settings(db)
    blocklist_terms = parse_blocklist(guard_cfg.custom_blocklist)
    active_msgs = await load_active_messages(db, conv.id, user_id)

    last_user_idx = max(
        (i for i, msg in enumerate(active_msgs) if msg.role == "user"),
        default=-1,
    )
    if last_user_idx < 0:
        yield format_sse("error", {"message": "Tidak ada pesan user untuk diproses."})
        return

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
        yield format_sse(
            "guard",
            {"action": "block", "findings": [f.to_dict() for f in latest_rep.findings]},
        )
        yield format_sse("error", {"message": "Blocked by AI Guard policy."})
        return

    guard_findings: list[GuardFinding] = list(latest_rep.findings)
    redacted_any = latest_rep.sanitized_text != latest_m.content
    user_goal = latest_rep.sanitized_text

    usable_budget = max(
        256, model.context_limit - model.max_output - settings.context_margin_tokens
    )
    file_context, seen_files = await build_attached_file_context(
        db, conv.id, user_id, max_file_tokens=int(usable_budget * 0.35)
    )
    attached_images = await load_attached_images(db, conv.id, user_id)

    rag_ctx = ""
    rag_hits: list[RagHit] = []
    if kb_collection_ids:
        parsed_cids: list[uuid.UUID] | None = None
        if "all" not in kb_collection_ids:
            parsed_cids = []
            for raw_cid in kb_collection_ids:
                try:
                    parsed_cids.append(uuid.UUID(raw_cid))
                except ValueError:
                    continue
        if "all" in kb_collection_ids or parsed_cids:
            rag_ctx, rag_hits = await search_knowledge_base(
                db,
                user_id,
                user_goal,
                collection_ids=parsed_cids,
                top_k=4,
                max_tokens=min(1400, int(usable_budget * 0.3)),
            )

    if guard_findings:
        await log_guard_incident(
            db,
            user_id=user_id,
            source="web",
            direction="input",
            action="redact" if redacted_any else "warn",
            findings=guard_findings,
        )

    history_turns: list[ChatTurn] = []
    for m in active_msgs[:-1]:
        history_turns.append(ChatTurn(role=m.role, content=m.content))
    if file_context:
        history_turns.append(ChatTurn(role="user", content=f"Berkas terlampir:\n{file_context}"))
    if rag_ctx:
        history_turns.append(ChatTurn(role="user", content=rag_ctx))
    history_turns.append(ChatTurn(role="user", content=user_goal, images=tuple(attached_images)))

    tokens_saved = 0
    if opt_cfg.compress_context:
        history_turns, tokens_saved = optimize_turns(history_turns, model.id)

    budget = fit_context_budget(
        history=history_turns,
        context_limit=model.context_limit,
        max_output=model.max_output,
        margin=settings.context_margin_tokens,
        system_prompt=build_system_prompt(model.display_name, model.id, effort=effort),
        model_id=model.id,
    )

    conv_id = conv.id
    db.expunge_all()
    await db.rollback()

    started = time.monotonic()
    total_tokens_in = 0
    total_tokens_out = 0
    total_cached_tokens = 0
    final_chunks: list[str] = []
    finished_ok = False
    had_error = False

    ticket = model_queue.enqueue(model.id, model.concurrency_limit)
    try:
        async for pos in ticket.wait_positions():
            yield format_sse("queued", {"position": pos, "model_id": model.id})

        yield format_sse(
            "meta",
            {
                "model_id": model.id,
                "prompt_tokens": budget.prompt_tokens,
                "budget_tokens": budget.budget_tokens,
                "dropped_turns": budget.dropped_turns,
                "summarized": budget.summarized,
                "cache_hit": False,
                "cache_layer": "none",
                "tokens_saved": tokens_saved,
                "routed_tier": route_decision.tier if route_decision else None,
                "routed_reason": route_decision.reason if route_decision else None,
                "agent_mode": True,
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

        # PHASE 1: PLAN
        yield format_sse(
            "agent_step",
            {"step": "plan", "title": "Menyusun rencana langkah", "status": "running"},
        )
        plan_turns = [
            ChatTurn(
                role="system",
                content=(
                    "Kamu adalah Planner Agent. Pecah permintaan user menjadi 2 sampai 3 "
                    "sub-tugas konkret yang ringkas. Jawab HANYA JSON array of strings, "
                    'contoh: ["Langkah 1", "Langkah 2"].'
                ),
            ),
            ChatTurn(role="user", content=user_goal),
        ]
        plan_res = await _collect_phase(
            provider, model, plan_turns, max_tokens=PLAN_MAX_TOKENS, effort="low"
        )
        total_tokens_in += plan_res.tokens_in
        total_tokens_out += plan_res.tokens_out
        total_cached_tokens += plan_res.cached_tokens
        if plan_res.error:
            had_error = True
            yield format_sse(
                "agent_step",
                {"step": "plan", "title": "Menyusun rencana langkah", "status": "error"},
            )
            yield format_sse("error", {"message": plan_res.error})
            return

        subtasks = parse_plan_steps(plan_res.text, user_goal)
        yield format_sse(
            "agent_step",
            {
                "step": "plan",
                "title": f"Rencana siap ({len(subtasks)} sub-tugas)",
                "status": "done",
                "latency_ms": plan_res.latency_ms,
                "subtasks": subtasks,
            },
        )

        # PHASE 2: EXECUTE SUBTASKS (bounded <= 3 steps, parallel if concurrency > 1)
        context_prefix = "\n\n".join(p for p in (file_context, rag_ctx) if p)
        subtask_outputs: list[tuple[str, str]] = []

        async def _run_subtask(idx: int, step_title: str) -> tuple[int, str, _PhaseResult]:
            exec_turns = [
                ChatTurn(
                    role="system",
                    content=(
                        "Kamu adalah Worker Agent. Kerjakan HANYA sub-tugas yang diberikan "
                        "secara padat, akurat, tanpa halusinasi. Jika tidak yakin, katakan."
                    ),
                ),
                ChatTurn(
                    role="user",
                    content=(
                        f"Tujuan utama user: {user_goal}\n"
                        f"Sub-tugas #{idx}: {step_title}\n"
                        + (f"\nKonteks referensi:\n{context_prefix}" if context_prefix else "")
                    ),
                ),
            ]
            res = await _collect_phase(
                provider, model, exec_turns, max_tokens=SUBTASK_MAX_TOKENS, effort=effort
            )
            return idx, step_title, res

        for i, title in enumerate(subtasks, start=1):
            yield format_sse(
                "agent_step",
                {"step": f"exec_{i}", "title": title, "status": "running"},
            )

        if model.concurrency_limit > 1 and len(subtasks) > 1:
            results = await asyncio.gather(
                *[_run_subtask(i, title) for i, title in enumerate(subtasks, start=1)]
            )
        else:
            results = []
            for i, title in enumerate(subtasks, start=1):
                results.append(await _run_subtask(i, title))

        for i, title, res in results:
            total_tokens_in += res.tokens_in
            total_tokens_out += res.tokens_out
            total_cached_tokens += res.cached_tokens
            if res.error:
                yield format_sse(
                    "agent_step",
                    {"step": f"exec_{i}", "title": title, "status": "error"},
                )
                subtask_outputs.append((title, f"[Gagal: {res.error}]"))
            else:
                yield format_sse(
                    "agent_step",
                    {
                        "step": f"exec_{i}",
                        "title": title,
                        "status": "done",
                        "latency_ms": res.latency_ms,
                    },
                )
                subtask_outputs.append((title, res.text))

        # PHASE 3: VERIFY & STREAM FINAL SYNTHESIS
        yield format_sse(
            "agent_step",
            {
                "step": "verify",
                "title": "Verifikasi & sintesis jawaban akhir",
                "status": "running",
            },
        )
        draft_notes = "\n\n".join(
            f"### Sub-tugas {i}: {title}\n{out}"
            for i, (title, out) in enumerate(subtask_outputs, start=1)
        )
        verify_turns = list(budget.messages)
        verify_turns.append(
            ChatTurn(
                role="user",
                content=(
                    "Berikut hasil kerja terstruktur dari tiap sub-tugas:\n\n"
                    f"{draft_notes}\n\n"
                    "Lakukan verifikasi silang: hilangkan kontradiksi atau klaim tanpa dasar, "
                    "lalu tulis jawaban akhir yang lengkap, rapi, dan langsung menjawab user."
                ),
            )
        )
        verify_started = time.monotonic()
        verify_in = sum(count_tokens(t.content, model.id) for t in verify_turns)
        verify_out: int | None = None
        verify_cached = 0
        v_stream = (
            provider.stream_chat(
                model=model,
                messages=verify_turns,
                tools=None,
                max_tokens_override=model.max_output,
                reasoning_effort=effort,
            )
            if isinstance(provider, OpenAICompatibleProvider)
            else provider.stream_chat(model=model, messages=verify_turns, tools=None)
        )
        async for ev in v_stream:
            if isinstance(ev, ReasoningDeltaEvent):
                if not guard_cfg.output_filter:
                    yield format_sse("reasoning", {"content": ev.content})
            elif isinstance(ev, DeltaEvent):
                final_chunks.append(ev.content)
                if not guard_cfg.output_filter:
                    yield format_sse("delta", {"content": ev.content})
            elif isinstance(ev, ErrorEvent):
                had_error = True
                yield format_sse(
                    "agent_step",
                    {"step": "verify", "title": "Verifikasi gagal", "status": "error"},
                )
                yield format_sse("error", {"message": ev.message})
                return
            elif isinstance(ev, DoneEvent):
                if ev.prompt_tokens is not None:
                    verify_in = ev.prompt_tokens
                if ev.completion_tokens is not None:
                    verify_out = ev.completion_tokens
                if ev.cached_tokens is not None and ev.cached_tokens > 0:
                    verify_cached = ev.cached_tokens

        total_tokens_in += verify_in
        total_tokens_out += (
            verify_out if verify_out is not None else count_tokens("".join(final_chunks), model.id)
        )
        total_cached_tokens += verify_cached
        yield format_sse(
            "agent_step",
            {
                "step": "verify",
                "title": "Verifikasi selesai",
                "status": "done",
                "latency_ms": int((time.monotonic() - verify_started) * 1000),
            },
        )
        if guard_cfg.output_filter and final_chunks:
            safe_text = inspect_text(
                "".join(final_chunks),
                direction="output",
                redact_secrets=guard_cfg.redact_secrets,
                redact_pii_id=guard_cfg.redact_pii_id,
                check_injection=False,
            ).sanitized_text
            yield format_sse("delta", {"content": safe_text})
        finished_ok = True
    finally:
        ticket.release()
        latency_ms = int((time.monotonic() - started) * 1000)
        full_text = "".join(final_chunks)
        if full_text and guard_cfg.output_filter:
            out_rep = inspect_text(
                full_text,
                direction="output",
                redact_secrets=guard_cfg.redact_secrets,
                redact_pii_id=guard_cfg.redact_pii_id,
                check_injection=False,
            )
            full_text = out_rep.sanitized_text
        if total_cached_tokens > 0:
            response_cache.record_provider_cached(total_cached_tokens)
        cost_usd = calculate_cost_usd(model, total_tokens_in, total_cached_tokens, total_tokens_out)
        status_label = "ok" if finished_ok else ("error" if had_error else "cancelled")
        assistant_msg_id: uuid.UUID | None = None

        async def _persist(session: AsyncSession) -> uuid.UUID | None:
            saved_id: uuid.UUID | None = None
            if full_text:
                msg = Message(
                    conversation_id=conv_id,
                    user_id=user_id,
                    role="assistant",
                    content=full_text,
                    token_count=count_tokens(full_text, model.id),
                    model_id=model.id,
                )
                session.add(msg)
                await session.execute(
                    update(Conversation)
                    .where(Conversation.id == conv_id)
                    .values(updated_at=utcnow())
                )
                await session.commit()
                saved_id = msg.id
            if ticket.granted:
                await record_usage(
                    session,
                    user_id=user_id,
                    conversation_id=conv_id,
                    model_id=model.id,
                    tokens_in=total_tokens_in,
                    tokens_out=total_tokens_out,
                    cached_tokens=total_cached_tokens,
                    tokens_saved=tokens_saved,
                    cost_usd=cost_usd,
                    cache_layer="provider" if total_cached_tokens > 0 else "none",
                    latency_ms=latency_ms,
                    status_label=status_label,
                    source="agent",
                )
            return saved_id

        try:
            assistant_msg_id = await asyncio.shield(_persist(db))
        except Exception as exc:
            logger.warning("Agent primary DB commit failed (%s), retrying fresh session", exc)
            try:
                async with get_session_factory()() as fresh_db:
                    assistant_msg_id = await asyncio.shield(_persist(fresh_db))
            except Exception as exc2:
                logger.error("Agent fresh DB commit failed: %s", exc2)

        if finished_ok:
            yield format_sse(
                "done",
                {
                    "message_id": str(assistant_msg_id) if assistant_msg_id else None,
                    "model_id": model.id,
                    "token_count": total_tokens_out,
                    "tokens_in": total_tokens_in,
                    "tokens_out": total_tokens_out,
                    "cached_tokens": total_cached_tokens,
                    "tokens_saved": tokens_saved,
                    "cost_usd": cost_usd,
                    "latency_ms": latency_ms,
                    "cache_hit": False,
                    "cache_layer": "provider" if total_cached_tokens > 0 else "none",
                    "agent_mode": True,
                },
            )
