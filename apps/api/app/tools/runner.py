import json
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.optimizer import compress_tool_output
from app.files.context import SeenFileRecord
from app.tools.calculator import CALCULATOR_TOOL_SCHEMA, safe_calculate
from app.tools.files import FILE_TOOL_SCHEMAS, run_read_file, run_search_in_files
from app.tools.mcp_client import McpToolBinding, execute_mcp_tool
from app.tools.settings import ToolFlags
from app.tools.web import (
    WEB_FETCH_TOOL_SCHEMA,
    WEB_SEARCH_TOOL_SCHEMA,
    SSRFBlockedError,
    run_web_fetch,
    run_web_search,
)


def build_enabled_tool_schemas(
    flags: ToolFlags,
    *,
    has_files: bool = False,
    mcp_schemas: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]] | None:
    schemas: list[dict[str, Any]] = list(FILE_TOOL_SCHEMAS) if has_files else []
    if flags.calculator:
        schemas.append(CALCULATOR_TOOL_SCHEMA)
    if flags.web_fetch:
        schemas.append(WEB_FETCH_TOOL_SCHEMA)
    if flags.web_search:
        schemas.append(WEB_SEARCH_TOOL_SCHEMA)
    if mcp_schemas:
        schemas.extend(mcp_schemas)
    return schemas or None


async def execute_tool(
    db: AsyncSession,
    user_id: uuid.UUID,
    conv_id: uuid.UUID,
    name: str,
    raw_arguments: str,
    flags: ToolFlags,
    *,
    mcp_dispatch: dict[str, McpToolBinding] | None = None,
    actor_role: str = "user",
    use_tool_cache: bool = True,
) -> tuple[str, list[SeenFileRecord]]:
    try:
        args: dict[str, Any] = json.loads(raw_arguments) if raw_arguments.strip() else {}
    except json.JSONDecodeError:
        return "Invalid JSON tool arguments.", []

    if mcp_dispatch and name in mcp_dispatch:
        out = await execute_mcp_tool(
            mcp_dispatch[name],
            args,
            actor_id=str(user_id),
            actor_role=actor_role,
            use_cache=use_tool_cache,
        )
        return out, []

    if name == "read_file":
        output, rec = await run_read_file(
            db=db,
            user_id=user_id,
            file_id=str(args.get("file_id", "")),
            start_chunk=int(args.get("start_chunk", 0)),
            max_chunks=int(args.get("max_chunks", 3)),
        )
        return compress_tool_output(output, max_chars=5000), ([rec] if rec is not None else [])

    if name == "search_in_files":
        out, recs = await run_search_in_files(
            db=db,
            user_id=user_id,
            query=str(args.get("query", "")),
            conv_id=conv_id,
            max_results=int(args.get("max_results", 4)),
        )
        return compress_tool_output(out, max_chars=4500), recs

    if name == "calculator":
        if not flags.calculator:
            return "Tool 'calculator' is disabled by administrator.", []
        try:
            return safe_calculate(str(args.get("expression", ""))), []
        except ValueError as exc:
            return f"Calculator error: {exc}", []

    if name == "web_fetch":
        if not flags.web_fetch:
            return "Tool 'web_fetch' is disabled by administrator.", []
        try:
            return compress_tool_output(await run_web_fetch(str(args.get("url", ""))), 5000), []
        except (SSRFBlockedError, ValueError) as exc:
            return f"Web fetch blocked: {exc}", []

    if name == "web_search":
        if not flags.web_search:
            return "Tool 'web_search' is disabled by administrator.", []
        try:
            return compress_tool_output(await run_web_search(str(args.get("query", ""))), 4000), []
        except (SSRFBlockedError, ValueError) as exc:
            return f"Web search blocked: {exc}", []

    return f"Unknown or disallowed tool: {name}", []
