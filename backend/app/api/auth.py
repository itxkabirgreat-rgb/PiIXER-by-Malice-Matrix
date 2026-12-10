"""Organizer authentication routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_auth, get_current_user, verify_request_origin
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.logging import get_logger, log_event
from app.models.user import User, UserSession
from app.repositories.audit import record_audit_log
from app.schemas.auth import AuthSessionResponse, LoginRequest, RegisterRequest, UserResponse
from app.schemas.common import MessageResponse
from app.services.auth.passwords import hash_password, needs_rehash, verify_password
from app.services.auth.sessions import create_user_session, revoke_session_by_token

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = get_logger(__name__)


def _set_auth_cookies(
    response: Response,
    *,
    raw_token: str,
    csrf_token: str,
    settings: Settings,
) -> None:
    max_age = settings.session_ttl_hours * 3600
    is_secure = bool(settings.cookie_secure)
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        max_age=max_age,
        httponly=True,
        secure=is_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=is_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/")
    response.delete_cookie(key=settings.csrf_cookie_name, path="/")


@router.post("/register", response_model=AuthSessionResponse, status_code=status.HTTP_201_CREATED)
async def register_organizer(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    verify_request_origin(request, settings)

    existing = (
        await db.execute(select(User).where(User.email == payload.email))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("An account with this email already exists", error_code="email_exists")

    password_hash = hash_password(payload.password)
    user = User(
        name=payload.name,
        email=payload.email,
        password_hash=password_hash,
        role="organizer",
        is_active=True,
    )
    db.add(user)
    await db.flush()

    raw_token, csrf_token, session_row = await create_user_session(
        db,
        user,
        ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    await record_audit_log(
        db,
        actor_id=user.id,
        action="organizer_registered",
        metadata={"role": user.role},
    )
    await db.commit()
    await db.refresh(user)

    _set_auth_cookies(response, raw_token=raw_token, csrf_token=csrf_token, settings=settings)
    log_event(logger, logging.INFO, "Organizer registered", user_id=str(user.id))
    return AuthSessionResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        expires_at=session_row.expires_at,
    )


@router.post("/login", response_model=AuthSessionResponse)
async def login_organizer(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    verify_request_origin(request, settings)

    user = (
        await db.execute(select(User).where(User.email == payload.email))
    ).scalar_one_or_none()

    if user is None or not verify_password(user.password_hash, payload.password):
        log_event(logger, logging.WARNING, "Failed login attempt", reason="invalid_credentials")
        raise AuthenticationError("Invalid email or password", error_code="invalid_credentials")

    if not user.is_active:
        log_event(
            logger,
            logging.WARNING,
            "Inactive account login rejected",
            user_id=str(user.id),
        )
        raise AuthenticationError("Account is inactive", error_code="account_inactive")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)

    raw_token, csrf_token, session_row = await create_user_session(
        db,
        user,
        ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    await record_audit_log(db, actor_id=user.id, action="organizer_logged_in")
    await db.commit()

    _set_auth_cookies(response, raw_token=raw_token, csrf_token=csrf_token, settings=settings)
    log_event(logger, logging.INFO, "Organizer logged in", user_id=str(user.id))
    return AuthSessionResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        expires_at=session_row.expires_at,
    )


@router.post("/logout", response_model=MessageResponse)
async def logout_organizer(
    request: Request,
    response: Response,
    auth: tuple[User, UserSession] = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    user, _ = auth
    raw_token = request.cookies.get(settings.session_cookie_name) or ""
    await revoke_session_by_token(db, raw_token)
    await record_audit_log(db, actor_id=user.id, action="organizer_logged_out")
    await db.commit()

    _clear_auth_cookies(response, settings)
    log_event(logger, logging.INFO, "Organizer logged out", user_id=str(user.id))
    return MessageResponse(message="Logged out successfully")


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(user)
