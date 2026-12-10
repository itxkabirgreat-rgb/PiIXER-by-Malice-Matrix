"""QR code schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class QRMetadataResponse(BaseModel):
    event_id: uuid.UUID
    public_url: str
    public_slug: str
    status: str
    base_url: str
    is_localhost_url: bool
    token_created_at: datetime
    png_download_path: str
    svg_download_path: str


class QRRegenerateRequest(BaseModel):
    rotate_token: bool = True
    reason: str | None = None


class QRFormatQuery(BaseModel):
    format: Literal["json", "png", "svg"] = "json"
