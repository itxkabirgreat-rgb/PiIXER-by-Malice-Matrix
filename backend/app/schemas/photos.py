"""Photo and bulk upload schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PhotoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID
    upload_batch_id: uuid.UUID | None
    storage_provider: str
    storage_key: str
    thumbnail_storage_key: str | None
    original_filename: str
    file_hash: str
    mime_type: str
    file_size: int
    width: int
    height: int
    upload_status: str
    processing_status: str
    faces_count: int = 0
    processed_at: datetime | None = None
    capture_timestamp: datetime | None
    created_at: datetime
    download_url: str
    thumbnail_url: str | None = None


class PhotoListResponse(BaseModel):
    items: list[PhotoResponse]
    total: int
    limit: int
    offset: int


class BatchUploadItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID | None = None
    original_filename: str
    status: Literal["uploaded", "duplicate", "failed"]
    file_hash: str | None = None
    file_size: int = 0
    photo_id: uuid.UUID | None = None
    error_code: str | None = None
    error_message: str | None = None
    photo: PhotoResponse | None = None


class BatchUploadResponse(BaseModel):
    batch_id: uuid.UUID
    event_id: uuid.UUID
    storage_provider: str
    status: str
    total_files: int
    completed_files: int
    duplicate_files: int
    failed_files: int
    total_bytes: int
    items: list[BatchUploadItemResponse]


class UploadBatchSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID
    event_name: str | None = None
    storage_provider: str
    status: str
    total_files: int
    completed_files: int
    duplicate_files: int
    failed_files: int
    total_bytes: int
    created_at: datetime
    updated_at: datetime
    items: list[BatchUploadItemResponse] = []


class UploadBatchListResponse(BaseModel):
    items: list[UploadBatchSummaryResponse]
    total: int
    limit: int
    offset: int


class PresignUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=3, max_length=64)
    file_size: int = Field(gt=0)
    file_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")


class PresignUploadResponse(BaseModel):
    photo_id: uuid.UUID
    storage_key: str
    upload_url: str
    method: str = "PUT"
    headers: dict[str, str]
    expires_in_seconds: int


class CompletePresignedUploadRequest(BaseModel):
    photo_id: uuid.UUID
    storage_key: str = Field(min_length=1, max_length=512)
    original_filename: str = Field(min_length=1, max_length=255)
    file_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    batch_id: uuid.UUID | None = None
