from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "Harness API"
    app_version: str = "0.1.0"
    app_secret_key: str = "dev-only-change-in-production"
    model_key_encryption_key: str = ""
    database_url: str = "postgresql+asyncpg://harness:harness_dev_password@db:5432/harness"
    cors_origins: str = "http://localhost:3000"
    session_cookie_name: str = "harness_session"
    csrf_cookie_name: str = "harness_csrf"
    session_ttl_days: int = 14
    cookie_secure: bool | None = None
    cookie_domain: str = ""
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_rate_limit_max: int = 15
    auth_rate_limit_window_sec: int = 300
    sse_keepalive_sec: float = 15.0
    context_margin_tokens: int = 256
    upload_dir: str = "./uploads"
    max_upload_bytes: int = 10 * 1024 * 1024
    extract_timeout_sec: float = 15.0
    max_chunk_tokens: int = 400
    default_user_rpm: int = 20
    default_daily_token_quota: int = 100_000
    admin_bootstrap_email: str = ""
    web_fetch_timeout_sec: float = 10.0
    web_fetch_max_bytes: int = 200_000
    web_search_url: str = "https://html.duckduckgo.com/html/"
    provider_sync_interval_sec: int = 300
    auto_migrate: bool = False

    @property
    def async_database_url(self) -> str:
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return "postgresql+asyncpg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+asyncpg://" + url[len("postgresql://") :]
        return url

    @property
    def is_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_env != "development"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
