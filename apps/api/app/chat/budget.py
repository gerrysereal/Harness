import json
import math
from dataclasses import dataclass
from typing import Any

from app.chat.prompt import SYSTEM_PROMPT


@dataclass(frozen=True)
class ChatTurn:
    role: str
    content: str
    images: tuple[str, ...] = ()
    tool_calls: tuple[dict[str, Any], ...] = ()
    tool_call_id: str | None = None


@dataclass(frozen=True)
class BudgetResult:
    messages: list[ChatTurn]
    prompt_tokens: int
    budget_tokens: int
    dropped_turns: int
    summarized: bool
    summary_text: str | None = None


def count_tokens(text: str, model_id: str | None = None) -> int:
    _ = model_id
    if not text:
        return 0
    # Conservative BPE heuristic suitable for Indonesian, English, code, and CJK.
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_chars
    return max(1, math.ceil(ascii_chars / 3.5 + non_ascii * 0.9))


def count_turn_tokens(turn: ChatTurn, model_id: str | None = None) -> int:
    return (
        count_tokens(turn.content, model_id)
        + 4
        + (count_tokens(json.dumps(turn.tool_calls), model_id) if turn.tool_calls else 0)
        + (count_tokens(turn.tool_call_id, model_id) if turn.tool_call_id else 0)
    )


def _compact_summary(dropped: list[ChatTurn], max_tokens: int, model_id: str | None) -> ChatTurn:
    parts = [f"{t.role}: {t.content.strip().replace(chr(10), ' ')[:120]}" for t in dropped[-6:]]
    header = "Ringkasan percakapan sebelumnya:\n"
    body = header + "\n".join(f"- {p}" for p in parts)
    while count_tokens(body, model_id) > max_tokens and len(body) > len(header) + 16:
        body = body[:-24].rstrip() + "..."
    return ChatTurn(role="system", content=body)


def fit_context_budget(
    history: list[ChatTurn],
    context_limit: int,
    max_output: int,
    margin: int = 256,
    system_prompt: str = SYSTEM_PROMPT,
    model_id: str | None = None,
    cached_summary: str | None = None,
) -> BudgetResult:
    sys_turn = ChatTurn(role="system", content=system_prompt)
    sys_tokens = count_turn_tokens(sys_turn, model_id)
    budget = max(context_limit - max_output - margin, sys_tokens + 32)
    remaining = max(0, budget - sys_tokens)

    kept_rev: list[ChatTurn] = []
    used = 0
    for turn in reversed(history):
        cost = count_turn_tokens(turn, model_id)
        if used + cost <= remaining or not kept_rev:
            if not kept_rev and cost > remaining and remaining > 12:
                max_chars = max(16, int((remaining - 6) * 3.0))
                turn = ChatTurn(role=turn.role, content=turn.content[:max_chars])
                cost = count_turn_tokens(turn, model_id)
            kept_rev.append(turn)
            used += cost
        else:
            break

    kept = list(reversed(kept_rev))
    dropped_count = len(history) - len(kept)
    messages: list[ChatTurn] = [sys_turn]
    summarized = False
    summary_text: str | None = None
    if dropped_count > 0:
        spare = remaining - used
        if spare >= 48:
            if cached_summary and count_tokens(cached_summary, model_id) <= spare - 8:
                summary_turn = ChatTurn(role="system", content=cached_summary)
            else:
                summary_turn = _compact_summary(history[:dropped_count], spare - 8, model_id)
            summary_text = summary_turn.content
            messages.append(summary_turn)
            used += count_turn_tokens(summary_turn, model_id)
            summarized = True

    messages.extend(kept)
    return BudgetResult(
        messages=messages,
        prompt_tokens=sys_tokens + used,
        budget_tokens=budget,
        dropped_turns=dropped_count,
        summarized=summarized,
        summary_text=summary_text,
    )
