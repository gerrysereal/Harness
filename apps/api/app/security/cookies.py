from datetime import UTC, datetime, timedelta

from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import User, UserSession
from app.security.passwords import generate_token, hash_token


def set_session_cookies(response: Response, raw_token: str, csrf_token: str) -> None:
    settings = get_settings()
    max_age = settings.session_ttl_days * 86400
    domain = settings.cookie_domain.strip() or None
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite=settings.cookie_samesite,
        domain=domain,
        max_age=max_age,
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        httponly=False,
        secure=settings.is_cookie_secure,
        samesite=settings.cookie_samesite,
        domain=domain,
        max_age=max_age,
        path="/",
    )


def clear_session_cookies(response: Response) -> None:
    settings = get_settings()
    domain = settings.cookie_domain.strip() or None
    response.delete_cookie(settings.session_cookie_name, domain=domain, path="/")
    response.delete_cookie(settings.csrf_cookie_name, domain=domain, path="/")


async def create_user_session(db: AsyncSession, user: User) -> tuple[str, UserSession]:
    settings = get_settings()
    raw_token = generate_token(32)
    csrf_token = generate_token(24)
    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        csrf_token=csrf_token,
        expires_at=datetime.now(UTC) + timedelta(days=settings.session_ttl_days),
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return raw_token, session
