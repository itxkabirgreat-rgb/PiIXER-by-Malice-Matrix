"""Public minimal health check and restricted internal dependency health endpoints."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_storage_registry
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AuthorizationError
from app.services.auth.sessions import resolve_user_session
from app.services.storage.factory import StorageRegistry

router = APIRouter(tags=["health"])


@router.get("/health")
async def public_health(settings: Settings = Depends(get_settings)) -> dict[str, str]:
    """Minimal liveness check exposing zero secrets or internal details."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "phase": "1",
    }


@router.get("/api/internal/health")
async def internal_dependency_health(
    request: Request,
    x_internal_token: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Check PostgreSQL + pgvector, Redis, and storage provider readiness."""
    authorized = False
    if settings.internal_health_token and x_internal_token:
        authorized = hmac.compare_digest(settings.internal_health_token, x_internal_token)
    if not authorized:
        raw_session = request.cookies.get(settings.session_cookie_name)
        if raw_session:
            try:
                await resolve_user_session(db, raw_session)
                authorized = True
            except Exception:
                authorized = False
    if not authorized:
        raise AuthorizationError(
            "Internal health endpoint requires valid internal token or organizer session",
            error_code="internal_health_forbidden",
        )

    pg_status: dict[str, Any] = {"healthy": False, "pgvector": False}
    try:
        await db.execute(text("SELECT 1"))
        ext = (
            await db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
        ).scalar_one_or_none()
        pg_status = {"healthy": True, "pgvector": bool(ext == 1)}
    except Exception as exc:
        pg_status = {"healthy": False, "pgvector": False, "error": exc.__class__.__name__}

    redis_status: dict[str, Any] = {"healthy": False}
    redis_client = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
    try:
        pong = await redis_client.ping()
        redis_status = {"healthy": bool(pong)}
    except Exception as exc:
        redis_status = {"healthy": False, "error": exc.__class__.__name__}
    finally:
        await redis_client.aclose()

    storage_results = {
        h.provider: {
            "configured": h.configured,
            "available": h.available,
            "healthy": h.healthy,
            "message": h.message,
        }
        for h in registry.check_all_health()
    }

    overall = (
        pg_status["healthy"]
        and pg_status["pgvector"]
        and redis_status["healthy"]
        and storage_results["local"]["healthy"]
    )
    return {
        "status": "ok" if overall else "degraded",
        "dependencies": {
            "postgres": pg_status,
            "redis": redis_status,
            "storage": storage_results,
        },
    }
