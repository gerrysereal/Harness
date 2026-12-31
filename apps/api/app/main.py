import asyncio
import contextlib
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.chat.discovery import sync_provider_models
from app.config import get_settings
from app.db import get_session_factory
from app.models import ModelProvider
from app.routes.admin import router as admin_router
from app.routes.admin_evals import router as admin_evals_router
from app.routes.admin_mcp import router as admin_mcp_router
from app.routes.admin_providers import router as admin_providers_router
from app.routes.api_keys import router as api_keys_router
from app.routes.artex_preview import router as artex_preview_router
from app.routes.artex_status import router as artex_status_router
from app.routes.auth import router as auth_router
from app.routes.chat import router as chat_router
from app.routes.conversations import router as conversations_router
from app.routes.files import router as files_router
from app.routes.guard import router as guard_router
from app.routes.health import router as health_router
from app.routes.kb import router as kb_router
from app.routes.messages import router as messages_router
from app.routes.models import router as models_router
from app.routes.my_models import router as my_models_router
from app.routes.openai_v1 import router as openai_v1_router
from app.routes.qa_runner import router as qa_runner_router
from app.routes.security_findings import router as security_findings_router
from app.routes.tools import router as tools_router
from app.routes.usage import router as usage_router
from app.routes.users import router as users_router


def _validate_runtime_security() -> None:
    settings = get_settings()
    if settings.app_env == "development":
        return
    if (
        settings.app_secret_key == "dev-only-change-in-production"
        or len(settings.app_secret_key) < 24
    ):
        raise RuntimeError("APP_SECRET_KEY must be a strong secret outside development")
    if not settings.model_key_encryption_key.strip():
        raise RuntimeError("MODEL_KEY_ENCRYPTION_KEY must be set outside development")
    if "*" in settings.cors_origin_list:
        raise RuntimeError("Wildcard CORS origin is not allowed outside development")


async def _periodic_provider_sync(interval_sec: int) -> None:
    while True:
        with contextlib.suppress(Exception):
            async with get_session_factory()() as db:
                providers = (
                    await db.scalars(
                        select(ModelProvider).where(
                            ModelProvider.enabled.is_(True),
                            ModelProvider.auto_sync.is_(True),
                        )
                    )
                ).all()
                for p in providers:
                    await sync_provider_models(db, p)
        await asyncio.sleep(interval_sec)


def _run_migrations_sync() -> None:
    api_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(api_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RuntimeError(f"Alembic migration failed (exit {proc.returncode}): {err_tail}")


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.auto_migrate or settings.app_env == "production":
        await asyncio.to_thread(_run_migrations_sync)
    interval = settings.provider_sync_interval_sec
    task: asyncio.Task[None] | None = None
    if interval > 0:
        task = asyncio.create_task(_periodic_provider_sync(interval))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def create_app() -> FastAPI:
    _validate_runtime_security()
    settings = get_settings()
    is_prod = settings.app_env == "production"
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=_lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Authorization"],
    )

    @app.middleware("http")
    async def security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-site"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; object-src 'none'; frame-ancestors 'none'"
        )
        if settings.app_env != "development":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(conversations_router)
    app.include_router(messages_router)
    app.include_router(models_router)
    app.include_router(my_models_router)
    app.include_router(chat_router)
    app.include_router(files_router)
    app.include_router(tools_router)
    app.include_router(usage_router)
    app.include_router(api_keys_router)
    app.include_router(admin_router)
    app.include_router(admin_evals_router)
    app.include_router(admin_mcp_router)
    app.include_router(admin_providers_router)
    app.include_router(openai_v1_router)
    app.include_router(qa_runner_router)
    app.include_router(security_findings_router)
    app.include_router(artex_status_router)
    app.include_router(artex_preview_router)
    app.include_router(guard_router)
    app.include_router(kb_router)
    return app


app = create_app()
