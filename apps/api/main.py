"""Root ASGI entrypoint for PaaS builders (Railpack/Runara)."""

from app.main import app

__all__ = ["app"]
