"""Pydantic schemas for attendee consent, search sessions, results, and temporary URL access."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ConsentNoticeResponse(BaseModel):
    """Plain-language biometric notice explaining processing, embeddings, purpose, and retention."""

    consent_version: str
    purpose: str
    face_processing_explanation: str
    embedding_explanation: str
    retention_policy: str
    score_disclaimer: str


class ConsentRequest(BaseModel):
    accepted: bool
    consent_version: str = Field(min_length=1, max_length=64)
    event_token: str | None = Field(default=None, min_length=16, max_length=256)


class ConsentResponse(BaseModel):
    search_id: uuid.UUID
    search_token: str
    event_slug: str
    consent_accepted: bool
    consent_version: str
    consented_at: datetime
    status: str
    expires_at: datetime
    consent_notice: ConsentNoticeResponse


class SearchMatchItemResponse(BaseModel):
    """Authorized matched photo metadata without exposing raw embeddings or storage paths."""

    photo_id: uuid.UUID
    match_score: float
    score_type: Literal["cosine_similarity"] = "cosine_similarity"
    matched_face_count: int
    thumbnail_url: str
    download_url: str
    url_expires_at: datetime


class SearchResultsResponse(BaseModel):
    """Paginated event-scoped search result payload."""

    search_id: uuid.UUID
    search_token: str | None = None
    event_slug: str
    status: str
    index_status: Literal["complete", "indexing_in_progress", "partial", "empty"]
    index_notice: str | None = None
    score_type: Literal["cosine_similarity"] = "cosine_similarity"
    score_disclaimer: str
    threshold_used: float | None = None
    total_matches: int
    limit: int
    offset: int
    has_more: bool
    results: list[SearchMatchItemResponse]


class SearchSessionStatusResponse(BaseModel):
    """Short-lived search session status without biometric or private gallery leaks."""

    search_id: uuid.UUID
    event_slug: str
    status: str
    consent_accepted: bool
    consent_version: str
    consented_at: datetime
    result_count: int
    threshold_used: float | None = None
    model_family: str | None = None
    model_version: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    expires_at: datetime
    completed_at: datetime | None = None
    temp_cleaned: bool
