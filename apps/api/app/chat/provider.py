import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.chat.budget import ChatTurn
from app.config import get_settings
from app.models.model_config import ModelConfig
from app.security.crypto import decrypt_secret
from app.security.public_http import PublicOnlyTransport, SSRFBlockedError

MAX_UPSTREAM_CHARS = 512_000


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
    finish_reason: str | None = None


@dataclass(frozen=True)
class ErrorEvent:
    message: str
    upstream_rejected: bool = False
    code: str = "upstream_error"
    upstream_status: int | None = None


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
            if isinstance(err, str) and err:
                return err[:220]
            if isinstance(parsed.get("detail"), str):
                return str(parsed["detail"])[:220]
    except json.JSONDecodeError:
        pass
    return raw[:220]


def _serialize_message(turn: ChatTurn) -> dict[str, Any]:
    if not turn.images:
        message: dict[str, Any] = {"role": turn.role, "content": turn.content}
        if turn.tool_calls:
            message["tool_calls"] = list(turn.tool_calls)
            if not turn.content:
                message["content"] = None
        if turn.tool_call_id:
            message["tool_call_id"] = turn.tool_call_id
        return message
    parts: list[dict[str, Any]] = [{"type": "text", "text": turn.content}]
    for img_url in turn.images:
        parts.append({"type": "image_url", "image_url": {"url": img_url}})
    return {"role": turn.role, "content": parts}


class OpenAICompatibleProvider:
    def __init__(self) -> None:
        # Small per-process compatibility memo; prevents repeated 4xx probes.
        self._no_stream_usage: set[tuple[str, str]] = set()

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
        *,
        max_tokens_override: int | None = None,
        reasoning_effort: str | None = None,
        temperature_override: float | None = None,
        tool_choice: str | dict[str, Any] | None = None,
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
            "temperature": (
                temperature_override if temperature_override is not None else model.temperature
            ),
            "top_p": 0.9,
            "stream": True,
        }
        if tools and model.supports_tools:
            base_payload["tools"] = tools
            if tool_choice is not None:
                base_payload["tool_choice"] = tool_choice

        upstream_key = (url, model.effective_upstream_id)
        payload = dict(base_payload)
        if upstream_key not in self._no_stream_usage:
            payload["stream_options"] = {"include_usage": True}
        if reasoning_effort in ("low", "high"):
            payload["reasoning_effort"] = reasoning_effort

        # Bounded read timeout prevents dead upstream proxies from hanging forever.
        timeout = httpx.Timeout(connect=20.0, read=65.0, write=30.0, pool=20.0)
        try:
            public_only = (
                model.owner_user_id is not None and get_settings().app_env != "development"
            )
            transport = PublicOnlyTransport(https_only=True) if public_only else None
            async with httpx.AsyncClient(
                timeout=timeout,
                transport=transport,
                trust_env=not public_only,
                follow_redirects=False,
            ) as client:
                for _attempt in range(3):
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if not 200 <= resp.status_code < 300:
                            error_buffer = bytearray()
                            async for part in resp.aiter_bytes():
                                error_buffer.extend(part[: max(0, 1024 - len(error_buffer))])
                                if len(error_buffer) >= 1024:
                                    break
                            detail = _extract_error_detail(bytes(error_buffer))
                            low = detail.lower()
                            # Retry only explicit parameter rejection before any generated output.
                            if resp.status_code in (400, 422):
                                if "stream_options" in payload and (
                                    "stream_options" in low or "include_usage" in low
                                ):
                                    payload.pop("stream_options")
                                    if len(self._no_stream_usage) >= 128:
                                        self._no_stream_usage.clear()
                                    self._no_stream_usage.add(upstream_key)
                                    continue
                                if "reasoning_effort" in payload and any(
                                    k in low
                                    for k in ("reasoning_effort", "unknown", "extra", "invalid")
                                ):
                                    payload.pop("reasoning_effort")
                                    continue
                            if has_images and any(
                                k in low for k in ("image", "vision", "multimodal", "unsupported")
                            ):
                                yield ErrorEvent(
                                    message=(
                                        f"Model '{model.display_name}' tidak mendukung pembacaan "
                                        "gambar (vision). Pilih model yang mendukung vision "
                                        "(mis. qwen2.5vl, llama3.2-vision, gemma3, GPT-4o, Gemini)."
                                    ),
                                    upstream_rejected=resp.status_code in (400, 422),
                                    code="upstream_vision_unsupported",
                                    upstream_status=resp.status_code,
                                )
                                return
                            suffix = f": {detail}" if detail else ""
                            yield ErrorEvent(
                                message=f"Model upstream error ({resp.status_code}){suffix}",
                                upstream_rejected=resp.status_code
                                in (400, 401, 403, 404, 422, 429),
                                code="upstream_http",
                                upstream_status=resp.status_code,
                            )
                            return

                        emitted_content = False
                        response_chars = 0
                        saw_finish = False
                        non_sse_lines: list[str] = []
                        async for line in resp.aiter_lines():
                            response_chars += len(line)
                            if response_chars > MAX_UPSTREAM_CHARS:
                                yield ErrorEvent(
                                    message="Upstream response exceeded the safety size limit",
                                    code="upstream_size_limit",
                                    upstream_status=resp.status_code,
                                )
                                return
                            stripped = line.strip()
                            if not stripped or stripped.startswith(":"):
                                continue
                            if not stripped.startswith("data:"):
                                if len(non_sse_lines) < 32:
                                    non_sse_lines.append(stripped)
                                continue
                            raw = stripped[5:].strip()
                            if not raw:
                                continue
                            if raw == "[DONE]":
                                if not emitted_content and not saw_finish:
                                    yield ErrorEvent(
                                        "Upstream returned an empty stream",
                                        code="upstream_empty",
                                        upstream_status=resp.status_code,
                                    )
                                    return
                                yield DoneEvent()
                                return
                            for ev in _parse_chunk(raw):
                                if isinstance(ev, ErrorEvent):
                                    yield ev
                                    return
                                if isinstance(ev, DoneEvent) and ev.finish_reason:
                                    saw_finish = True
                                if isinstance(
                                    ev, (DeltaEvent, ReasoningDeltaEvent, ToolCallDeltaEvent)
                                ):
                                    emitted_content = True
                                yield ev

                        # Handle non-SSE JSON body returned with HTTP 200 (some 3rd-party proxies).
                        if not emitted_content and non_sse_lines:
                            joined = "\n".join(non_sse_lines)
                            parsed_events = _parse_chunk(joined)
                            if parsed_events:
                                for ev in parsed_events:
                                    yield ev
                                return
                            err_detail = _extract_error_detail(joined.encode("utf-8"))
                            err_msg = (
                                f"Respons upstream tidak valid: {err_detail}"
                                if err_detail
                                else "Model upstream mengembalikan respons kosong."
                            )
                            yield ErrorEvent(
                                message=err_msg,
                                code="upstream_invalid_response",
                                upstream_status=resp.status_code,
                            )
                            return

                        if not emitted_content and not saw_finish:
                            yield ErrorEvent(
                                message=(
                                    f"Model '{model.display_name}' menutup koneksi tanpa mengirim "
                                    "jawaban (kemungkinan timeout/rate-limit upstream)."
                                ),
                                code="upstream_empty",
                                upstream_status=resp.status_code,
                            )
                        elif not saw_finish:
                            # Do not turn a cut-off stream into a cacheable successful answer.
                            yield ErrorEvent(
                                "Upstream stream ended before a completion marker",
                                code="upstream_incomplete",
                                upstream_status=resp.status_code,
                            )
                        return
        except SSRFBlockedError:
            yield ErrorEvent(
                message="BYOK endpoint blocked by public network policy",
                upstream_rejected=True,
                code="network_policy",
            )
        except (httpx.ConnectTimeout, httpx.ConnectError, httpx.PoolTimeout) as exc:
            # No completion request reached the upstream on this attempt.
            # The only earlier attempts were explicit parameter rejections.
            yield ErrorEvent(
                message=f"Cannot connect to model endpoint: {exc.__class__.__name__}",
                upstream_rejected=True,
                code={
                    httpx.ConnectTimeout: "connect_timeout",
                    httpx.ConnectError: "connect_error",
                    httpx.PoolTimeout: "pool_timeout",
                }.get(type(exc), "connect_error"),
            )
        except httpx.ReadTimeout:
            yield ErrorEvent(
                message=(
                    f"Timeout menunggu respons dari model '{model.display_name}' (>65 detik). "
                    "Coba ulangi atau pilih model lain."
                ),
                code="read_timeout",
            )
        except httpx.HTTPError as exc:
            yield ErrorEvent(
                message=f"Cannot reach model endpoint: {exc.__class__.__name__}",
                code="transport_error",
            )


# Never persist arbitrary vendor-supplied code/type strings or the message body.
# A numeric code in a JSON error envelope is not the HTTP transport status.
_STREAM_ERROR_CODES = {
    "429": "rate_limit",
    "rate_limit_exceeded": "rate_limit",
    "rate_limit_error": "rate_limit",
    "too_many_requests": "rate_limit",
    "insufficient_quota": "quota",
    "quota_exceeded": "quota",
    "402": "quota",
    "billing_error": "quota",
    "400": "invalid_request",
    "422": "invalid_request",
    "invalid_request_error": "invalid_request",
    "invalid_request": "invalid_request",
    "context_length_exceeded": "context_limit",
    "401": "auth",
    "403": "auth",
    "authentication_error": "auth",
    "invalid_api_key": "auth",
    "permission_error": "auth",
    "404": "model",
    "model_not_found": "model",
    "500": "server",
    "502": "server",
    "503": "server",
    "server_error": "server",
    "internal_error": "server",
    "overloaded_error": "overloaded",
    "overloaded": "overloaded",
    "529": "overloaded",
    "408": "timeout",
    "504": "timeout",
    "timeout": "timeout",
    "timeout_error": "timeout",
}


def _stream_error_code(err: object) -> str:
    if isinstance(err, dict):
        for field in ("code", "type"):
            value = err.get(field)
            if type(value) is int or isinstance(value, str):
                label = _STREAM_ERROR_CODES.get(str(value).strip().lower())
                if label is not None:
                    return f"upstream_stream_{label}"
    return "upstream_stream_error"


def _parse_chunk(raw: str) -> list[StreamEvent]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []

    usage = data.get("usage")
    usage_events: list[StreamEvent] = []
    if isinstance(usage, dict):

        def token_count(value: Any) -> int | None:
            return value if type(value) is int and 0 <= value <= 2_147_483_647 else None

        details = usage.get("prompt_tokens_details")
        cached = token_count(details.get("cached_tokens")) if isinstance(details, dict) else None
        if cached is None:
            cached = token_count(usage.get("prompt_cache_hit_tokens"))
        usage_events.append(
            DoneEvent(
                prompt_tokens=token_count(usage.get("prompt_tokens")),
                completion_tokens=token_count(usage.get("completion_tokens")),
                cached_tokens=cached,
            )
        )

    # Keep provider-reported usage even if the same HTTP 200 envelope reports an error.
    err_obj = data.get("error")
    if isinstance(err_obj, dict) or (isinstance(err_obj, str) and err_obj.strip()):
        msg = (
            str(err_obj.get("message") or err_obj.get("code") or "Upstream error")
            if isinstance(err_obj, dict)
            else err_obj.strip()
        )[:220]
        return [
            *usage_events,
            ErrorEvent(
                message=f"Model upstream error: {msg}",
                code=_stream_error_code(err_obj),
                upstream_status=200,
            ),
        ]

    events: list[StreamEvent] = []
    choices = data.get("choices") or []
    if not isinstance(choices, list) or (choices and not isinstance(choices[0], dict)):
        return [
            *usage_events,
            ErrorEvent("Invalid upstream choices", code="upstream_protocol", upstream_status=200),
        ]
    if choices:
        first = choices[0]
        raw_delta = first.get("delta")
        raw_msg = first.get("message")
        delta: dict[str, Any] = (
            raw_delta
            if isinstance(raw_delta, dict)
            else (raw_msg if isinstance(raw_msg, dict) else {})
        )
        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            events.append(ReasoningDeltaEvent(content=reasoning))
        if isinstance(delta.get("content"), str) and delta["content"]:
            events.append(DeltaEvent(content=delta["content"]))
        tool_calls = delta.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            return [
                *usage_events,
                ErrorEvent(
                    "Invalid upstream tool calls", code="upstream_protocol", upstream_status=200
                ),
            ]
        for tc in tool_calls:
            if not isinstance(tc, dict) or not isinstance(tc.get("function") or {}, dict):
                return [
                    *usage_events,
                    ErrorEvent(
                        "Invalid upstream tool call", code="upstream_protocol", upstream_status=200
                    ),
                ]
            fn = tc.get("function") or {}
            if (
                type(tc.get("index", 0)) is not int
                or tc.get("index", 0) < 0
                or (tc.get("id") is not None and not isinstance(tc["id"], str))
                or (fn.get("name") is not None and not isinstance(fn["name"], str))
                or (fn.get("arguments") is not None and not isinstance(fn["arguments"], str))
            ):
                return [
                    *usage_events,
                    ErrorEvent(
                        "Invalid upstream tool call fields",
                        code="upstream_protocol",
                        upstream_status=200,
                    ),
                ]
            events.append(
                ToolCallDeltaEvent(
                    index=int(tc.get("index", 0)),
                    call_id=tc.get("id"),
                    name=fn.get("name"),
                    arguments_delta=fn.get("arguments") or "",
                )
            )
        finish_reason = first.get("finish_reason")
        if isinstance(finish_reason, str):
            events.append(DoneEvent(finish_reason=finish_reason))
    return [*events, *usage_events]
