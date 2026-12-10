"""Audit log repository helper with secret redaction."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import redact_dict, request_id_ctx
from app.models.audit import AuditLog


async def record_audit_log(
    db: AsyncSession,
    *,
    action: str,
    actor_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Persist an audit log entry after scrubbing any sensitive keys or signed URLs."""
    entry = AuditLog(
        actor_id=actor_id,
        event_id=event_id,
        action=action,
        request_id=request_id_ctx.get(),
        metadata_json=redact_dict(metadata) if metadata else None,
    )
    db.add(entry)
    await db.flush()
    return entry
