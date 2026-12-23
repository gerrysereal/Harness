"""Fallback parser for XML / JSON tool calls leaked into delta.content.

Ollama's OpenAI-compatible streaming endpoint occasionally leaks Qwen3-Coder
(`<function=NAME><parameter=KEY>VALUE</parameter></function></tool_call>`)
or Qwen2.5/Hermes (`<tool_call>{"name":..., "arguments":...}</tool_call>`)
blocks as plain text instead of structured `delta.tool_calls`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

_TAG_PREFIXES = ("<tool_call", "<function=")

_XML_FUNC_RE = re.compile(
    r"(?:<tool_call>\s*)?<function=([A-Za-z0-9_.-]+)\s*>(.*?)</function>(?:\s*</tool_call>)?",
    re.DOTALL,
)
_XML_PARAM_RE = re.compile(
    r"<parameter=([A-Za-z0-9_.-]+)\s*>(.*?)</parameter>",
    re.DOTALL,
)
_JSON_CALL_RE = re.compile(
    r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
    re.DOTALL,
)
_STRAY_CLOSING_RE = re.compile(r"</?(?:tool_call|function|parameter)[^>]*>", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedToolCall:
    name: str
    arguments_json: str


def might_be_tool_tag_prefix(text: str) -> bool:
    """True while buffered prefix could still be the start of a leaked tool-call tag."""
    stripped = text.lstrip()
    if not stripped:
        return True
    lower = stripped.lower()
    for prefix in _TAG_PREFIXES:
        if lower.startswith(prefix) or prefix.startswith(lower):
            return True
    return False


def _coerce_param_value(raw: str) -> Any:
    val = raw
    if val.startswith("\r\n"):
        val = val[2:]
    elif val.startswith("\n"):
        val = val[1:]
    if val.endswith("\r\n"):
        val = val[:-2]
    elif val.endswith("\n"):
        val = val[:-1]
    trimmed = val.strip()
    if trimmed in ("true", "false"):
        return trimmed == "true"
    if trimmed.isdigit() and (len(trimmed) == 1 or not trimmed.startswith("0")):
        return int(trimmed)
    if (trimmed.startswith("{") and trimmed.endswith("}")) or (
        trimmed.startswith("[") and trimmed.endswith("]")
    ):
        try:
            return json.loads(trimmed)
        except json.JSONDecodeError:
            pass
    return val


def parse_text_tool_calls(
    text: str,
    valid_names: set[str] | None = None,
) -> tuple[list[ParsedToolCall], str]:
    """Extract leaked XML/JSON tool calls and return (calls, cleaned_text)."""
    if not text or ("<function=" not in text and "<tool_call" not in text):
        return [], text

    calls: list[ParsedToolCall] = []
    remaining = text

    def _handle_xml(match: re.Match[str]) -> str:
        fn_name = match.group(1).strip()
        if valid_names is not None and fn_name not in valid_names:
            return match.group(0)
        body = match.group(2)
        params: dict[str, Any] = {}
        for pm in _XML_PARAM_RE.finditer(body):
            params[pm.group(1).strip()] = _coerce_param_value(pm.group(2))
        calls.append(
            ParsedToolCall(
                name=fn_name,
                arguments_json=json.dumps(params, ensure_ascii=False),
            )
        )
        return ""

    remaining = _XML_FUNC_RE.sub(_handle_xml, remaining)

    def _handle_json(match: re.Match[str]) -> str:
        raw_obj = match.group(1).strip()
        try:
            obj = json.loads(raw_obj)
        except json.JSONDecodeError:
            return match.group(0)
        if not isinstance(obj, dict):
            return match.group(0)
        fn_name = str(obj.get("name") or "").strip()
        if not fn_name or (valid_names is not None and fn_name not in valid_names):
            return match.group(0)
        raw_args = obj.get("arguments", {})
        if isinstance(raw_args, str):
            args_json = raw_args
        else:
            args_dict = raw_args if isinstance(raw_args, dict) else {}
            args_json = json.dumps(args_dict, ensure_ascii=False)
        calls.append(ParsedToolCall(name=fn_name, arguments_json=args_json))
        return ""

    remaining = _JSON_CALL_RE.sub(_handle_json, remaining)
    if calls:
        remaining = _STRAY_CLOSING_RE.sub("", remaining).strip()
    return calls, remaining
