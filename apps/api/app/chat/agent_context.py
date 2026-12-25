"""Opt-in coding context deduplication; no model calls or shared state.

Keep a full first copy and reference only byte-identical repeated metadata or
read-only results. The newest unique content and native tool protocol are never
trimmed. Process in order so adding turns doesn't rewrite previous prefixes.
"""

from __future__ import annotations

import re
from dataclasses import replace
from itertools import islice

from app.chat.budget import ChatTurn, count_turn_tokens

_MIN_CHARS = 256
_MAX_CHARS = 32_000
_MAX_ENTRIES = 64
_MAX_ARGS = 8_192
_READ_ONLY_TOOLS = frozenset(
    {"read_file", "read_files", "list_files", "list_code_definition_names", "search_files"}
)

_ENV_OPEN = re.compile(r"(?m)^<environment_details>[ \t]*\r?\n")
_ENV_CLOSE = re.compile(r"(?m)^</environment_details>[ \t]*(?:\r?\n)?\Z")
_SECTION = re.compile(r"(?m)^# [^\r\n]+(?:\r?\n|$)")
_STATIC_HEADING = re.compile(
    r"# (?:VSCode Visible Files|VSCode Open Tabs|Git Remote URLs|"
    r"Current Working Directory \([^\r\n]+\) Files)"
)


def _eligible(text: str) -> bool:
    return _MIN_CHARS <= len(text) <= _MAX_CHARS


def _compress_environment(
    content: str, message_index: int, seen: dict[tuple[str, str], int]
) -> str:
    """Only touch exact repeats in a single terminal Cline workspace snapshot."""
    opening = _ENV_OPEN.search(content)
    closing = _ENV_CLOSE.search(content)
    if (
        not opening
        or not closing
        or closing.start() < opening.end()
        or content.count("<environment_details>") != 1
        or content.count("</environment_details>") != 1
    ):
        return content
    block = content[opening.end() : closing.start()]
    sections = list(islice(_SECTION.finditer(block), _MAX_ENTRIES + 1))
    if not sections or len(sections) > _MAX_ENTRIES:
        return content
    parts = [content[: opening.end()], block[: sections[0].start()]]
    for index, match in enumerate(sections):
        heading = match.group()
        end = sections[index + 1].start() if index + 1 < len(sections) else len(block)
        body = block[match.end() : end]
        parts.append(heading)
        if _STATIC_HEADING.fullmatch(heading.strip()) and _eligible(body):
            key = heading, body
            earlier = seen.get(key)
            if earlier is not None and earlier < message_index:
                marker = (
                    f"[Harness: this section is unchanged from message {earlier}; "
                    "the full section is present there.]\n\n"
                )
                if len(marker) < len(body):
                    parts.append(marker)
                    continue
            elif len(seen) < _MAX_ENTRIES:
                seen[key] = message_index
        parts.append(body)
    parts.append(content[closing.start() :])
    return "".join(parts)


def compact_agent_turns(
    turns: list[ChatTurn], model_id: str
) -> tuple[list[ChatTurn], int]:
    """Return compacted turns and a conservative local estimate of input saved."""
    environments: dict[tuple[str, str], int] = {}
    call_specs: dict[str, tuple[str, str]] = {}
    seen_results: dict[tuple[str, str, str], int] = {}
    result: list[ChatTurn] = []
    saved = 0
    for index, turn in enumerate(turns, 1):
        original = turn
        if turn.role == "assistant":
            for call in turn.tool_calls:
                call_id = call.get("id")
                fn = call.get("function")
                if not isinstance(call_id, str) or not isinstance(fn, dict):
                    continue
                name, args = fn.get("name"), fn.get("arguments")
                if (
                    isinstance(name, str)
                    and name in _READ_ONLY_TOOLS
                    and isinstance(args, str)
                    and len(args) <= _MAX_ARGS
                    and len(call_specs) < _MAX_ENTRIES
                    and call_id not in call_specs
                ):
                    call_specs[call_id] = (name, args)
        elif (
            turn.role == "user"
            and not turn.tool_calls
            and not turn.tool_call_id
            and not turn.images
        ):
            content = _compress_environment(turn.content, index, environments)
            if content != turn.content:
                turn = replace(turn, content=content)
        elif turn.role == "tool" and turn.tool_call_id:
            spec = call_specs.pop(turn.tool_call_id, None)
            if spec is not None and not turn.images and _eligible(turn.content):
                key_result = (*spec, turn.content)
                earlier_result = seen_results.get(key_result)
                if earlier_result is not None:
                    marker = (
                        f"[Harness: identical read-only tool result to message {earlier_result}; "
                        "the full result is present there. This call returned the same content.]"
                    )
                    if len(marker) < len(turn.content):
                        turn = replace(turn, content=marker)
                elif len(seen_results) < _MAX_ENTRIES:
                    seen_results[key_result] = index
        if turn is not original:
            delta = count_turn_tokens(original, model_id) - count_turn_tokens(turn, model_id)
            if delta > 0:
                saved += delta
            else:
                turn = original
        result.append(turn)
    return result, saved
