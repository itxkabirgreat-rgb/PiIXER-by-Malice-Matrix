"""Privacy-safe fixed-window rate limiter (Redis-backed with in-memory fallback)."""

from __future__ import annotations

import hashlib
import logging
import threading
import time
import uuid

from fastapi import Request
from redis.asyncio import Redis

from app.core.config import Settings, get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger, log_event

logger = get_logger(__name__)

_MEMORY_LOCK = threading.Lock()
_MEMORY_COUNTERS: dict[str, tuple[int, float]] = {}


def reset_in_memory_rate_limits() -> None:
    """Clear in-process fallback rate limit buckets (used in isolated tests)."""
    with _MEMORY_LOCK:
        _MEMORY_COUNTERS.clear()


def _hashed_client_identifier(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    raw_host = forwarded or (request.client.host if request.client else "unknown")
    return hashlib.sha256(raw_host.encode()).hexdigest()[:24]


def _increment_memory_bucket(bucket_key: str, window_seconds: int) -> int:
    now = time.monotonic()
    with _MEMORY_LOCK:
        # Opportunistically prune stale entries to avoid unbounded growth
        expired = [k for k, (_cnt, exp) in _MEMORY_COUNTERS.items() if exp <= now]
        for k in expired:
            del _MEMORY_COUNTERS[k]

        entry = _MEMORY_COUNTERS.get(bucket_key)
        if entry is None or entry[1] <= now:
            _MEMORY_COUNTERS[bucket_key] = (1, now + window_seconds)
            return 1
        new_count = entry[0] + 1
        _MEMORY_COUNTERS[bucket_key] = (new_count, entry[1])
        return new_count


async def enforce_public_rate_limit(
    request: Request,
    *,
    scope: str,
    event_id: uuid.UUID | None = None,
    settings: Settings | None = None,
) -> None:
    """Enforce per-client-hash request rate limit using Redis, falling back to memory."""
    cfg = settings or get_settings()
    limit = cfg.search_rate_limit_requests
    window = cfg.search_rate_limit_window_seconds
    client_hash = _hashed_client_identifier(request)
    scope_event = str(event_id) if event_id else "global"
    bucket_window = int(time.time() // window)
    key = f"grabpic:rl:{scope}:{scope_event}:{client_hash}:{bucket_window}"

    count: int | None = None
    redis_client = Redis.from_url(
        cfg.redis_url,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )
    try:
        async with redis_client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window + 2)
            res = await pipe.execute()
            count = int(res[0])
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "Redis rate limiter unavailable; using in-process fallback",
            scope=scope,
            error_type=exc.__class__.__name__,
        )
        count = _increment_memory_bucket(key, window)
    finally:
        await redis_client.aclose()

    if count is not None and count > limit:
        raise AppError(
            "Too many requests; please wait a moment before trying again",
            status_code=429,
            error_code="rate_limit_exceeded",
            details={"retry_after_seconds": window},
        )
