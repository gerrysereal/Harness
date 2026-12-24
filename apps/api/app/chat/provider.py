import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.chat.budget import ChatTurn
from app.models.model_config import ModelConfig
from app.security.crypto import decrypt_secret


@dataclass(frozen=True)
class DeltaEvent:
    content: str


@dataclass(frozen=True)
class ReasoningDeltaEvent:
    content: str


@dataclass(frozen=True)
class ToolCallDeltaEvent:
    index: int
    call_id: str | None
    name: str | None
    arguments_delta: str


@dataclass(frozen=True)
class DoneEvent:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_tokens: int | None = None


@dataclass(frozen=True)
class ErrorEvent:
    message: str


StreamEvent = DeltaEvent | ReasoningDeltaEvent | ToolCallDeltaEvent | DoneEvent | ErrorEvent


class ChatProvider(Protocol):
    def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]: ...


def _extract_error_detail(body: bytes) -> str:
    raw = body[:1024].decode("utf-8", errors="replace").strip()
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and isinstance(err.get("message"), str):
                return str(err["message"])[:220]
            if isinstance(parsed.get("detail"), str):
                return str(parsed["detail"])[:220]
    except json.JSONDecodeError:
        pass
    return raw[:220]


def _serialize_message(turn: ChatTurn) -> dict[str, Any]:
    if not turn.images:
        return {"role": turn.role, "content": turn.content}
    parts: list[dict[str, Any]] = [{"type": "text", "text": turn.content}]
    for img_url in turn.images:
        parts.append({"type": "image_url", "image_url": {"url": img_url}})
    return {"role": turn.role, "content": parts}


class OpenAICompatibleProvider:
    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
        *,
        max_tokens_override: int | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        url = f"{model.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        api_key = decrypt_secret(model.api_key_encrypted)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        has_images = any(m.images for m in messages)
        base_payload: dict[str, Any] = {
            "model": model.effective_upstream_id,
            "messages": [_serialize_message(m) for m in messages],
            "max_tokens": max_tokens_override or model.max_output,
            "temperature": model.temperature,
            "top_p": 0.9,
            "stream": True,
        }
        if tools and model.supports_tools:
            base_payload["tools"] = tools

        attempts: list[dict[str, Any]] = []
        if reasoning_effort in ("low", "medium", "high") and reasoning_effort != "medium":
            attempts.append({**base_payload, "reasoning_effort": reasoning_effort})
        attempts.append(base_payload)

        timeout = httpx.Timeout(connect=30.0, read=None, write=30.0, pool=30.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                for idx, payload in enumerate(attempts):
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code >= 400:
                            detail = _extract_error_detail(await resp.aread())
                            low = detail.lower()
                            # Auto-fallback if upstream rejects reasoning_effort field.
                            if (
                                idx == 0
                                and len(attempts) > 1
                                and resp.status_code in (400, 422)
                                and any(
                                    k in low
                                    for k in ("reasoning_effort", "unknown", "extra", "invalid")
                                )
                            ):
                                continue
                            if has_images and any(
                                k in low
                                for k in ("image", "vision", "multimodal", "unsupported")
                            ):
                                yield ErrorEvent(
                                    message=(
                                        f"Model '{model.display_name}' tidak mendukung pembacaan "
                                        "gambar (vision). Pilih model yang mendukung vision "
                                        "(mis. qwen2.5vl, llama3.2-vision, gemma3, GPT-4o, Gemini)."
                                    )
                                )
                                return
                            suffix = f": {detail}" if detail else ""
                            yield ErrorEvent(
                                message=f"Model upstream error ({resp.status_code}){suffix}"
                            )
                            return
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            raw = line[5:].strip()
                            if not raw:
                                continue
                            if raw == "[DONE]":
                                yield DoneEvent()
                                return
                            for ev in _parse_chunk(raw):
                                yield ev
                        return
        except httpx.HTTPError as exc:
            yield ErrorEvent(message=f"Cannot reach model endpoint: {exc.__class__.__name__}")


def _parse_chunk(raw: str) -> list[StreamEvent]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    events: list[StreamEvent] = []
    choices = data.get("choices") or []
    if choices:
        delta = choices[0].get("delta") or {}
        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            events.append(ReasoningDeltaEvent(content=reasoning))
        if isinstance(delta.get("content"), str) and delta["content"]:
            events.append(DeltaEvent(content=delta["content"]))
        for tc in delta.get("tool_calls") or []:
            fn = tc.get("function") or {}
            events.append(
                ToolCallDeltaEvent(
                    index=int(tc.get("index", 0)),
                    call_id=tc.get("id"),
                    name=fn.get("name"),
                    arguments_delta=str(fn.get("arguments", "")),
                )
            )
    usage = data.get("usage")
    if isinstance(usage, dict):
        cached: int | None = None
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
            cached = int(details["cached_tokens"])
        elif isinstance(usage.get("prompt_cache_hit_tokens"), int):
            cached = int(usage["prompt_cache_hit_tokens"])
        events.append(
            DoneEvent(
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                cached_tokens=cached,
            )
        )
    return events
