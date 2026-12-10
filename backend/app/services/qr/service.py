"""Dynamic event access token management and QR PNG/SVG rendering."""

from __future__ import annotations

import hashlib
import io
import secrets
from datetime import UTC, datetime
from urllib.parse import urlparse

import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthorizationError, NotFoundError, ValidationAppError
from app.models.event import Event, EventAccessToken
from app.repositories.audit import record_audit_log


def hash_event_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an event public access token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def encrypt_event_token(raw_token: str, settings: Settings) -> str:
    """AEAD-encrypt the raw event access token for authorized organizer retrieval."""
    fernet = Fernet(settings.fernet_key)
    return fernet.encrypt(raw_token.encode("utf-8")).decode("ascii")


def decrypt_event_token(ciphertext: str, settings: Settings) -> str:
    """Decrypt stored AEAD event token ciphertext."""
    fernet = Fernet(settings.fernet_key)
    try:
        return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValidationAppError(
            "Unable to unwrap stored event access token; rotate QR token to issue a new key",
            error_code="token_decrypt_failed",
            status_code=500,
        ) from exc


def validate_public_base_url(base_url: str, *, app_env: str = "development") -> tuple[str, bool]:
    """Validate PUBLIC_BASE_URL and report whether it points to localhost/loopback."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        raise ValidationAppError(
            "PUBLIC_BASE_URL is missing or empty",
            error_code="invalid_public_base_url",
            status_code=500,
        )
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationAppError(
            "PUBLIC_BASE_URL must be a valid http(s) URL",
            error_code="invalid_public_base_url",
            status_code=500,
        )
    host = (parsed.hostname or "").lower()
    is_local = host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}  # noqa: S104
    if app_env in {"staging", "production"} and is_local:
        raise ValidationAppError(
            "PUBLIC_BASE_URL cannot use localhost in staging or production",
            error_code="localhost_base_url_forbidden",
            status_code=500,
        )
    return cleaned, is_local


def build_public_event_url(raw_token: str, settings: Settings) -> tuple[str, str, bool]:
    """Construct attendee public URL from validated PUBLIC_BASE_URL and token."""
    base_url, is_local = validate_public_base_url(
        settings.public_base_url,
        app_env=settings.app_env,
    )
    return f"{base_url}/e/{raw_token}", base_url, is_local


def generate_raw_event_token() -> str:
    """Generate a 256-bit cryptographically random URL-safe event token."""
    return secrets.token_urlsafe(32)


def render_qr_png(target_url: str, *, box_size: int = 10, border: int = 4) -> bytes:
    """Render deterministic QR PNG bytes encoding target_url."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0B1120", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_qr_svg(target_url: str, *, box_size: int = 10, border: int = 4) -> bytes:
    """Render deterministic QR SVG XML bytes encoding target_url."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
        image_factory=qrcode.image.svg.SvgPathImage,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image()
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


async def issue_event_access_token(
    db: AsyncSession,
    event: Event,
    *,
    settings: Settings | None = None,
    revoke_existing: bool = True,
) -> tuple[str, EventAccessToken]:
    """Issue a new high-entropy event access token, optionally revoking prior active tokens."""
    cfg = settings or get_settings()
    if revoke_existing:
        now = datetime.now(UTC)
        await db.execute(
            update(EventAccessToken)
            .where(EventAccessToken.event_id == event.id, EventAccessToken.status == "active")
            .values(status="revoked", revoked_at=now)
        )

    raw_token = generate_raw_event_token()
    token_hash = hash_event_token(raw_token)
    token_cipher = encrypt_event_token(raw_token, cfg)

    token_row = EventAccessToken(
        event_id=event.id,
        token_hash=token_hash,
        token_ciphertext=token_cipher,
        status="active",
    )
    db.add(token_row)
    event.public_token_hash = token_hash
    await db.flush()
    return raw_token, token_row


async def get_active_event_token_info(
    db: AsyncSession,
    event: Event,
    *,
    settings: Settings | None = None,
) -> tuple[str, str, str, bool, EventAccessToken]:
    """Return (raw_token, public_url, base_url, is_localhost, token_row) for active event."""
    cfg = settings or get_settings()
    if event.status in {"inactive", "deleting", "delete_failed"}:
        raise ValidationAppError(
            "QR access is unavailable while event is inactive or pending deletion",
            error_code="event_inactive",
            status_code=409,
        )

    stmt = (
        select(EventAccessToken)
        .where(
            EventAccessToken.event_id == event.id,
            EventAccessToken.status == "active",
            EventAccessToken.revoked_at.is_(None),
        )
        .order_by(EventAccessToken.created_at.desc())
        .limit(1)
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise NotFoundError("No active access token found for event", error_code="token_not_found")
    if row.expires_at is not None and row.expires_at <= datetime.now(UTC):
        raise ValidationAppError(
            "Event access token has expired",
            error_code="token_expired",
            status_code=410,
        )

    raw_token = decrypt_event_token(row.token_ciphertext, cfg)
    public_url, base_url, is_local = build_public_event_url(raw_token, cfg)
    return raw_token, public_url, base_url, is_local, row


async def rotate_event_qr_token(
    db: AsyncSession,
    event: Event,
    *,
    actor_id,
    rotate_token: bool = True,
    settings: Settings | None = None,
) -> tuple[str, str, str, bool, EventAccessToken]:
    """Rotate token (revoking prior tokens) or re-validate active token for updated base URL."""
    cfg = settings or get_settings()
    if event.status in {"inactive", "deleting", "delete_failed"}:
        raise ValidationAppError(
            "Cannot regenerate QR code for an inactive event",
            error_code="event_inactive",
            status_code=409,
        )

    if rotate_token:
        raw_token, token_row = await issue_event_access_token(
            db, event, settings=cfg, revoke_existing=True
        )
        action = "qr_token_rotated"
    else:
        raw_token, _, _, _, token_row = await get_active_event_token_info(db, event, settings=cfg)
        action = "qr_regenerated"

    public_url, base_url, is_local = build_public_event_url(raw_token, cfg)
    await record_audit_log(
        db,
        actor_id=actor_id,
        event_id=event.id,
        action=action,
        metadata={"base_url": base_url, "rotate_token": rotate_token},
    )
    return raw_token, public_url, base_url, is_local, token_row


async def resolve_public_event_by_token(db: AsyncSession, raw_token: str) -> Event:
    """Resolve an attendee token using SHA-256 hash only, rejecting revoked/expired/inactive."""
    if not raw_token or len(raw_token) < 16:
        raise NotFoundError("Event access link is invalid", error_code="invalid_event_token")

    token_hash = hash_event_token(raw_token)
    stmt = (
        select(EventAccessToken)
        .options(selectinload(EventAccessToken.event))
        .where(EventAccessToken.token_hash == token_hash)
    )
    token_row = (await db.execute(stmt)).scalar_one_or_none()
    if token_row is None:
        raise NotFoundError("Event access link was not found", error_code="invalid_event_token")
    if token_row.status != "active" or token_row.revoked_at is not None:
        raise AuthorizationError(
            "This event QR link has been revoked",
            error_code="event_token_revoked",
        )
    if token_row.expires_at is not None and token_row.expires_at <= datetime.now(UTC):
        raise AuthorizationError(
            "This event QR link has expired",
            error_code="event_token_expired",
        )
    event = token_row.event
    if event is None or event.status != "active":
        raise AuthorizationError(
            "This event is currently inactive or unavailable",
            error_code="event_inactive",
        )
    return event
