from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.schemas.files import ReadFileToolRequest, SearchFilesToolRequest, ToolOutputResponse
from app.security.deps import AuthContext, require_csrf
from app.tools.calculator import safe_calculate
from app.tools.files import run_read_file, run_search_in_files
from app.tools.settings import get_tool_flags
from app.tools.web import SSRFBlockedError, run_web_fetch, run_web_search

router = APIRouter(prefix="/tools", tags=["tools"])


class CalculateRequest(BaseModel):
    expression: str = Field(min_length=1, max_length=200)


class WebFetchRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)


@router.post("/read_file", response_model=ToolOutputResponse)
async def tool_read_file(
    payload: ReadFileToolRequest,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ToolOutputResponse:
    output, record = await run_read_file(
        db=db,
        user_id=auth.user.id,
        file_id=payload.file_id,
        start_chunk=payload.start_chunk,
        max_chunks=payload.max_chunks,
    )
    return ToolOutputResponse(output=output, seen=[record.to_dict()] if record else [])


@router.post("/search_in_files", response_model=ToolOutputResponse)
async def tool_search_in_files(
    payload: SearchFilesToolRequest,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ToolOutputResponse:
    output, records = await run_search_in_files(
        db=db,
        user_id=auth.user.id,
        query=payload.query,
        conv_id=payload.conversation_id,
        max_results=payload.max_results,
    )
    return ToolOutputResponse(output=output, seen=[r.to_dict() for r in records])


@router.post("/calculate", response_model=ToolOutputResponse)
async def tool_calculate(
    payload: CalculateRequest,
    _auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ToolOutputResponse:
    flags = await get_tool_flags(db)
    if not flags.calculator:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Calculator is disabled")
    try:
        return ToolOutputResponse(output=safe_calculate(payload.expression), seen=[])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/web_fetch", response_model=ToolOutputResponse)
async def tool_web_fetch(
    payload: WebFetchRequest,
    _auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ToolOutputResponse:
    flags = await get_tool_flags(db)
    if not flags.web_fetch:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Web fetch is disabled")
    try:
        out = await run_web_fetch(payload.url)
        return ToolOutputResponse(output=out, seen=[])
    except (SSRFBlockedError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/web_search", response_model=ToolOutputResponse)
async def tool_web_search(
    payload: WebSearchRequest,
    _auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ToolOutputResponse:
    flags = await get_tool_flags(db)
    if not flags.web_search:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Web search is disabled")
    try:
        out = await run_web_search(payload.query)
        return ToolOutputResponse(output=out, seen=[])
    except (SSRFBlockedError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
