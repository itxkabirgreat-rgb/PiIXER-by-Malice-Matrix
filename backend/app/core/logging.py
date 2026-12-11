"""Structured JSON logging with request correlation and secret redaction."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_ctx: ContextVar[str | None] = ContextVar("user_id", default=None)
event_id_ctx: ContextVar[str | None] = ContextVar("event_id", default=None)

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "access_key",
    "secret_key",
    "signed_url",
    "presigned",
    "embedding",
    "vector",
    "biometric",
    "face_crop",
    "selfie",
    "csrf",
)

_URL_SIG_RE = re.compile(
    r"((?:X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token|Signature|AWSAccessKeyId)=)[^&\s]+",
    re.IGNORECASE,
)


def redact_value(key: str, value: Any) -> Any:
    """Scrub sensitive fields before logging or auditing."""
    lowered = key.lower()
    if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
        return "[REDACTED]"
    if isinstance(value, dict):
        return redact_dict(value)
    if isinstance(value, list):
        return [redact_value(key, item) for item in value]
    if isinstance(value, str):
        return _URL_SIG_RE.sub(r"\1[REDACTED]", value)
    return value


def redact_dict(data: dict[str, Any] | None) -> dict[str, Any]:
    """Return a shallow-copied redacted dictionary safe for structured logs and audit metadata."""
    if not data:
        return {}
    return {k: redact_value(k, v) for k, v in data.items()}


class StructuredJsonFormatter(logging.Formatter):
    """Render log records as single-line JSON with correlation identifiers."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _URL_SIG_RE.sub(r"\1[REDACTED]", record.getMessage()),
        }
        req_id = request_id_ctx.get()
        usr_id = user_id_ctx.get()
        evt_id = event_id_ctx.get()
        if req_id:
            payload["request_id"] = req_id
        if usr_id:
            payload["user_id"] = usr_id
        if evt_id:
            payload["event_id"] = evt_id

        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(redact_dict(extra_fields))

        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__

        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root and application loggers to emit structured JSON."""
    handler = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    for noisy in ("botocore", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return module logger."""
    return logging.getLogger(name)


def log_event(
    logger: logging.Logger,
    level: int,
    message: str,
    **fields: Any,
) -> None:
    """Emit a structured log record with redacted extra fields."""
    logger.log(level, message, extra={"extra_fields": redact_dict(fields)})
