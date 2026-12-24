import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.schemas.auth import AuthResponse, LoginRequest, SignupRequest, UserPublic
from app.security.cookies import clear_session_cookies, create_user_session, set_session_cookies
from app.security.deps import AuthContext, get_current_auth, require_csrf
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import enforce_auth_rate_limit

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: SignupRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    enforce_auth_rate_limit(request, "signup")
    existing = await db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    settings = get_settings()
    bootstrap_email = settings.admin_bootstrap_email.strip().lower()
    assigned_role = "user"
    if bootstrap_email and payload.email == bootstrap_email:
        if settings.app_env != "development":
            token = settings.admin_bootstrap_token
            if len(token) < 32 or not secrets.compare_digest(
                token.encode(), (payload.admin_bootstrap_token or "").encode()
            ):
                raise HTTPException(
                    status_code=403, detail="Admin bootstrap requires authorization"
                )
        assigned_role = "admin"
    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        role=assigned_role,
        locale=payload.locale,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    raw_token, session = await create_user_session(db, user)
    set_session_cookies(response, raw_token, session.csrf_token)
    return AuthResponse(user=UserPublic.model_validate(user), csrf_token=session.csrf_token)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    enforce_auth_rate_limit(request, "login")
    user = await db.scalar(select(User).where(User.email == payload.email))
    if user is None or not verify_password(user.password_hash, payload.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled")

    bootstrap_email = get_settings().admin_bootstrap_email.strip().lower()
    if (
        get_settings().app_env == "development"
        and bootstrap_email
        and user.email.lower() == bootstrap_email
        and user.role != "admin"
    ):
        user.role = "admin"
        await db.commit()
        await db.refresh(user)

    raw_token, session = await create_user_session(db, user)
    set_session_cookies(response, raw_token, session.csrf_token)
    return AuthResponse(user=UserPublic.model_validate(user), csrf_token=session.csrf_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    await db.delete(auth.session)
    await db.commit()
    clear_session_cookies(response)


@router.get("/me", response_model=AuthResponse)
async def me(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    bootstrap_email = get_settings().admin_bootstrap_email.strip().lower()
    if (
        get_settings().app_env == "development"
        and bootstrap_email
        and auth.user.email.lower() == bootstrap_email
        and auth.user.role != "admin"
    ):
        auth.user.role = "admin"
        await db.commit()
        await db.refresh(auth.user)
    return AuthResponse(
        user=UserPublic.model_validate(auth.user),
        csrf_token=auth.session.csrf_token,
    )
