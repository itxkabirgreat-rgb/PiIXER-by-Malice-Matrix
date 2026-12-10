"""Storage provider, health, usage, and validation schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class StorageProviderInfo(BaseModel):
    provider: Literal["local", "s3"]
    display_name: str
    description: str
    configured: bool
    available: bool
    healthy: bool
    missing_config: list[str] = []
    error_message: str | None = None
    destination_summary: str
    details: dict[str, Any] = {}


class StorageProvidersResponse(BaseModel):
    providers: list[StorageProviderInfo]
    default_provider: Literal["local", "s3"] = "local"


class StorageHealthResponse(BaseModel):
    overall_healthy: bool
    providers: list[StorageProviderInfo]


class StorageProviderUsage(BaseModel):
    provider: Literal["local", "s3"]
    configured: bool
    available: bool
    object_count: int
    total_bytes: int
    database_photo_count: int
    database_photo_bytes: int
    warn_threshold_bytes: int | None = None
    threshold_exceeded: bool = False
    estimated_monthly_cost_usd: float | None = None
    cost_warning: str | None = None
    error_message: str | None = None


class StorageUsageResponse(BaseModel):
    organizer_total_photos: int
    organizer_total_bytes: int
    providers: list[StorageProviderUsage]


class StorageValidateRequest(BaseModel):
    provider: Literal["local", "s3"] = Field(...)


class StorageValidateResponse(BaseModel):
    provider: Literal["local", "s3"]
    valid: bool
    configured: bool
    healthy: bool
    missing_config: list[str] = []
    message: str
    details: dict[str, Any] = {}
