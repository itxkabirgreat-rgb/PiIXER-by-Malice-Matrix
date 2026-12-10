"""Shared FastAPI dependencies for authentication, CSRF, settings, and storage."""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.logging import user_id_ctx
from app.models.user import User, UserSession
from app.services.auth.sessions import resolve_user_session, verify_csrf_tokens
from app.services.storage.factory import StorageRegistry

_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_storage_registry(settings: Settings = Depends(get_settings)) -> StorageRegistry:
    return StorageRegistry(settings)


def verify_request_origin(request: Request, settings: Settings) -> None:
    """Reject cross-origin browser state-changing requests from disallowed origins."""
    origin = request.headers.get("origin")
    if not origin:
        return
    normalized_origin = origin.strip().rstrip("/")
    allowed = set(settings.cors_origin_list)
    req_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    allowed.add(req_origin)
    parsed_public = urlparse(settings.public_base_url)
    if parsed_public.scheme and parsed_public.netloc:
        allowed.add(f"{parsed_public.scheme}://{parsed_public.netloc}")
    if normalized_origin not in allowed:
        raise AuthorizationError(
            "Cross-origin request rejected",
            error_code="cross_origin_forbidden",
        )


async def get_current_auth(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> tuple[User, UserSession]:
    """Authenticate organizer session cookie and enforce CSRF protection on mutations."""
    auth_header = request.headers.get("authorization")
    raw_token = request.cookies.get(settings.session_cookie_name)

    if not raw_token:
        if auth_header:
            raise AuthenticationError(
                "Invalid or unsupported authorization token",
                error_code="invalid_token",
            )
        raise AuthenticationError("Authentication required", error_code="missing_authentication")

    user, session_row = await resolve_user_session(db, raw_token)
    user_id_ctx.set(str(user.id))

    if request.method.upper() in _UNSAFE_METHODS:
        verify_request_origin(request, settings)
        header_csrf = request.headers.get("x-csrf-token")
        cookie_csrf = request.cookies.get(settings.csrf_cookie_name)
        if not verify_csrf_tokens(session_row.csrf_token, header_csrf, cookie_csrf):
            raise AuthorizationError(
                "Missing or invalid CSRF token",
                error_code="csrf_validation_failed",
            )

    return user, session_row


async def get_current_user(
    auth: tuple[User, UserSession] = Depends(get_current_auth),
) -> User:
    return auth[0]
