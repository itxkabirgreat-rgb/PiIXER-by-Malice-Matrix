"""Event CRUD and public access schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.search import ConsentNoticeResponse

StorageProviderType = Literal["local", "s3"]
EventStatusType = Literal["draft", "active", "inactive"]


class EventCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    event_date: datetime
    location: str | None = Field(default=None, max_length=255)
    storage_provider: StorageProviderType = "local"
    status: EventStatusType = "active"

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Event name must be at least 2 characters")
        return cleaned

    @field_validator("description", "location")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class EventUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    event_date: datetime | None = None
    location: str | None = Field(default=None, max_length=255)
    status: EventStatusType | None = None
    storage_provider: StorageProviderType | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Event name must be at least 2 characters")
        return cleaned


class EventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organizer_id: uuid.UUID
    name: str
    description: str | None
    event_date: datetime
    location: str | None
    public_slug: str
    public_url: str | None = None
    status: str
    storage_provider: str
    storage_locked: bool
    photo_count: int = 0
    storage_bytes: int = 0
    queued_jobs_count: int = 0
    created_at: datetime
    updated_at: datetime


class EventListResponse(BaseModel):
    items: list[EventResponse]
    total: int
    limit: int
    offset: int


class EventPublicResponse(BaseModel):
    name: str
    description: str | None
    event_date: datetime
    location: str | None
    status: str
    photo_count: int
    public_slug: str | None = None
    phase2_ready: bool = False
    consent_notice: ConsentNoticeResponse | None = None
    extra_metadata: dict[str, Any] | None = None
