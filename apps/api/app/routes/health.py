import asyncio
import re
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db import get_engine

router = APIRouter(tags=["health"])
_BUILD_REVISION_FILE = Path(__file__).resolve().parent.parent / "_build_revision"


@lru_cache(maxsize=1)
def get_build_revision() -> str:
    # Written by the build, not derived from a mutable runtime version label.
    try:
        revision = _BUILD_REVISION_FILE.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "unknown"
    if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision):
        return revision
    return "unknown"


def _live(response: Response) -> dict[str, str]:
    settings = get_settings()
    response.headers["Cache-Control"] = "no-store"
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "revision": get_build_revision(),
    }


@router.get("/")
async def root_health(response: Response) -> dict[str, str]:
    return _live(response)


@router.get("/healthz")
async def healthz(response: Response) -> dict[str, str]:
    return _live(response)


@router.get("/readyz", responses={503: {"description": "Database not ready"}})
async def readyz(response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    # Bound checkout, connect, query and normal release together. No provider calls.
    try:
        async with asyncio.timeout(get_settings().db_readiness_timeout_sec):
            async with get_engine().connect() as connection:
                await connection.execute(text("SELECT 1"))
    except (TimeoutError, OSError, SQLAlchemyError):
        # Do not disclose SQL, credentials, driver messages or internal addresses.
        response.status_code = 503
        return {"status": "not_ready", "database": "unavailable"}
    return {"status": "ready", "database": "ok"}
