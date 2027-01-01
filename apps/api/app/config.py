from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr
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
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=2, ge=0, le=50)
    db_pool_timeout_sec: float = Field(default=5.0, ge=0.1, le=60.0)
    db_connect_timeout_sec: float = Field(default=5.0, ge=0.1, le=60.0)
    db_readiness_timeout_sec: float = Field(default=2.0, ge=0.1, le=10.0)
    cors_origins: str = "http://localhost:3000"
    session_cookie_name: str = "harness_session"
    csrf_cookie_name: str = "harness_csrf"
    session_ttl_days: int = 14
    cookie_secure: bool | None = None
    cookie_domain: str = ""
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_rate_limit_max: int = 15
    auth_rate_limit_window_sec: int = 300
    sse_keepalive_sec: float = 5.0
    context_margin_tokens: int = 256
    upload_dir: str = "./uploads"
    max_upload_bytes: int = 10 * 1024 * 1024
    extract_timeout_sec: float = 15.0
    max_chunk_tokens: int = 400
    default_user_rpm: int = 20
    max_inflight_chat_requests: int = 16
    api_max_input_tokens: int = 16_384
    api_max_output_tokens: int = 4096
    api_enforce_estimated_quota: bool = True
    api_error_retry_cooldown_sec: int = 4
    response_cache_entries: int = 128
    semantic_cache_entries: int = 64
    tool_cache_entries: int = 64
    default_daily_token_quota: int = 100_000
    admin_bootstrap_email: str = ""
    admin_bootstrap_token: str = ""
    web_fetch_timeout_sec: float = 10.0
    web_fetch_max_bytes: int = 200_000
    web_search_url: str = "https://html.duckduckgo.com/html/"
    provider_sync_interval_sec: int = 300
    auto_migrate: bool = False
    qa_runner_token: SecretStr = SecretStr("")
    qa_runner_projects: str = ""
    artex_status_token: SecretStr = SecretStr("")
    artex_status_owner_id: str = ""
    artex_findings_token: SecretStr = SecretStr("")
    artex_findings_project: str = ""
    artex_findings_source_instance: str = ""
    artex_findings_registry_enabled: bool = False

    @property
    def async_database_url(self) -> str:
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql+asyncpg://" + url[len("postgres://") :]
        elif url.startswith("postgresql://"):
            url = "postgresql+asyncpg://" + url[len("postgresql://") :]
        if not url.startswith("postgresql+asyncpg://"):
            return url
        parts = urlsplit(url)
        if not parts.query:
            return url
        params: list[tuple[str, str]] = []
        has_ssl = False
        sslmode_val: str | None = None
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            low = k.lower()
            if low == "sslmode":
                sslmode_val = v.lower()
            elif low == "channel_binding":
                continue
            else:
                if low == "ssl":
                    has_ssl = True
                params.append((k, v))
        if sslmode_val and not has_ssl:
            if sslmode_val == "disable":
                params.append(("ssl", "disable"))
            elif sslmode_val in ("require", "verify-ca", "verify-full", "prefer"):
                params.append(("ssl", "require"))
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment)
        )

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
