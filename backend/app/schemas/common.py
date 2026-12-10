"""Shared response and pagination schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class MessageResponse(BaseModel):
    message: str


class ErrorResponse(BaseModel):
    error_code: str
    message: str
    request_id: str | None = None
    details: dict[str, Any] = {}


class PaginationMeta(BaseModel):
    total: int
    limit: int
    offset: int
