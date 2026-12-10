"""Server-side opaque session management and CSRF verification."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AuthenticationError
from app.models.user import User, UserSession


def hash_session_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an opaque session token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def create_user_session(
    db: AsyncSession,
    user: User,
    *,
    ttl_hours: int,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[str, str, UserSession]:
    """Create and persist a new revocable session with a session-bound CSRF token."""
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    now = datetime.now(UTC)
    expires_at = now + timedelta(hours=ttl_hours)

    session_row = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        csrf_token=csrf_token,
        user_agent=(user_agent or "")[:512] or None,
        ip_address=(ip_address or "")[:64] or None,
        expires_at=expires_at,
    )
    db.add(session_row)
    await db.flush()
    return raw_token, csrf_token, session_row


async def resolve_user_session(db: AsyncSession, raw_token: str) -> tuple[User, UserSession]:
    """Validate session token, expiration, revocation, and user active status."""
    if not raw_token or len(raw_token) < 16:
        raise AuthenticationError("Invalid session token", error_code="invalid_token")

    token_hash = hash_session_token(raw_token)
    stmt = (
        select(UserSession)
        .options(selectinload(UserSession.user))
        .where(UserSession.token_hash == token_hash)
    )
    result = await db.execute(stmt)
    session_row = result.scalar_one_or_none()
    if session_row is None:
        raise AuthenticationError("Invalid session token", error_code="invalid_token")
    if session_row.revoked_at is not None:
        raise AuthenticationError("Session has been revoked", error_code="session_revoked")
    if session_row.expires_at <= datetime.now(UTC):
        raise AuthenticationError("Session has expired", error_code="session_expired")
    if session_row.user is None or not session_row.user.is_active:
        raise AuthenticationError("Account is inactive", error_code="account_inactive")

    return session_row.user, session_row


def verify_csrf_tokens(session_csrf: str, header_csrf: str | None, cookie_csrf: str | None) -> bool:
    """Verify constant-time match between session-bound CSRF secret, header, and cookie."""
    if not session_csrf or not header_csrf or not cookie_csrf:
        return False
    return hmac.compare_digest(session_csrf, header_csrf) and hmac.compare_digest(
        session_csrf, cookie_csrf
    )


async def revoke_session_by_token(db: AsyncSession, raw_token: str) -> None:
    """Revoke an existing session token if present."""
    if not raw_token:
        return
    token_hash = hash_session_token(raw_token)
    await db.execute(
        update(UserSession)
        .where(UserSession.token_hash == token_hash, UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
