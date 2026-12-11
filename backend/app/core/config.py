"""Application configuration with startup validation."""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = Path(__file__).resolve().parents[3]
_PROJECT_BASE_DIR = _REPO_ROOT if (_REPO_ROOT / "backend").is_dir() else _BACKEND_ROOT


class Settings(BaseSettings):
    """Centralized, validated application configuration."""

    model_config = SettingsConfigDict(
        env_file=(str(_REPO_ROOT / ".env"), str(_BACKEND_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "GRABPIC"
    log_level: str = "INFO"
    enable_swagger: bool = True

    # Security
    secret_key: str = Field(
        default="dev-insecure-change-me-32-bytes-minimum-secret-key",
        min_length=16,
    )
    token_encryption_key: str = ""
    cookie_secure: bool | None = None
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_cookie_name: str = "grabpic_session"
    csrf_cookie_name: str = "grabpic_csrf"
    session_ttl_hours: int = Field(default=24, ge=1, le=720)
    internal_health_token: str = ""

    # URLs & CORS
    public_base_url: str = "http://localhost:3000"
    backend_internal_url: str = "http://127.0.0.1:8000"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Database
    database_url: str = "postgresql+psycopg://grabpic:grabpic_dev_password@127.0.0.1:5432/grabpic"

    # Redis & Celery (Phase 2 infrastructure ready)
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_broker_url: str = "redis://127.0.0.1:6379/1"
    celery_result_backend: str = "redis://127.0.0.1:6379/2"

    # Local Storage
    grabpic_local_storage_path: str = "./grabpic_storage"

    # S3-Compatible / Cloudflare R2 Storage
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_bucket_name: str = ""
    s3_region: str = "auto"
    s3_presigned_upload_ttl_seconds: int = Field(default=600, ge=30, le=3600)
    s3_presigned_download_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    s3_storage_warn_bytes: int = Field(default=8_589_934_592, ge=1024)
    s3_estimated_cost_per_gb_usd: float = Field(default=0.015, ge=0.0)

    # Upload Limits & Image Safety
    max_upload_file_bytes: int = Field(default=26_214_400, ge=1024)
    max_upload_batch_bytes: int = Field(default=262_144_000, ge=1024)
    max_upload_batch_files: int = Field(default=100, ge=1, le=1000)
    max_image_pixels: int = Field(default=80_000_000, ge=10_000)
    max_image_dimension: int = Field(default=16_000, ge=256)
    max_concurrent_uploads: int = Field(default=4, ge=1, le=32)
    thumbnail_max_size: int = Field(default=640, ge=128, le=2048)

    # Computer Vision Pipeline (Phase 2)
    vision_models_dir: str = "./backend/vision_models"
    vision_detector_model: str = "yunet_2026may"
    vision_recognizer_model: str = "sface_2021dec"
    vision_use_gpu: bool = False
    vision_require_model_checksum: bool = True
    vision_max_processing_dimension: int = Field(default=2048, ge=320, le=8192)
    vision_min_image_dimension: int = Field(default=32, ge=16, le=512)
    vision_max_faces_per_photo: int = Field(default=100, ge=1, le=1000)
    vision_min_face_size: int = Field(default=24, ge=12, le=512)
    vision_detector_score_threshold: float = Field(default=0.6, ge=0.1, le=0.99)
    vision_detector_nms_threshold: float = Field(default=0.3, ge=0.05, le=0.95)
    vision_detector_top_k: int = Field(default=5000, ge=50, le=20000)
    vision_min_blur_variance: float = Field(default=15.0, ge=0.0, le=10000.0)
    vision_min_face_in_bounds_ratio: float = Field(default=0.5, ge=0.1, le=1.0)
    vision_embedding_dimension: int = Field(default=128, ge=16, le=4096)

    # Background Processing & Retry Policy (Phase 2 Part 2)
    celery_auto_enqueue_on_upload: bool = True
    celery_broker_connect_timeout_seconds: float = Field(default=1.0, ge=0.1, le=30.0)
    processing_job_max_attempts: int = Field(default=3, ge=1, le=20)
    processing_retry_backoff_base_seconds: int = Field(default=30, ge=1, le=3600)
    processing_retry_backoff_max_seconds: int = Field(default=900, ge=10, le=86400)
    processing_stuck_timeout_seconds: int = Field(default=300, ge=30, le=86400)

    # Event-Scoped Selfie Search, Consent & Privacy (Phase 2 Part 3)
    search_consent_version: str = "v1-2026-12"
    search_session_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    search_media_url_ttl_seconds: int = Field(default=120, ge=15, le=1800)
    search_selfie_max_file_bytes: int = Field(default=10_485_760, ge=1024, le=26_214_400)
    search_similarity_threshold: float = Field(default=0.45, ge=-1.0, le=1.0)
    search_min_similarity_threshold: float = Field(default=0.35, ge=-1.0, le=1.0)
    search_max_results: int = Field(default=100, ge=1, le=500)
    search_rate_limit_requests: int = Field(default=20, ge=1, le=1000)
    search_rate_limit_window_seconds: int = Field(default=60, ge=5, le=3600)
    search_temp_stale_seconds: int = Field(default=300, ge=30, le=86400)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        raw = value.strip()
        if not raw:
            raise ValueError("DATABASE_URL must be configured")
        if raw.startswith("postgresql://"):
            raw = "postgresql+psycopg://" + raw.removeprefix("postgresql://")
        if not raw.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must use PostgreSQL (postgresql+psycopg://)")
        return raw

    @field_validator("public_base_url")
    @classmethod
    def validate_public_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned:
            raise ValueError("PUBLIC_BASE_URL must not be empty")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("PUBLIC_BASE_URL must be a valid http(s) URL with host")
        return cleaned

    @field_validator("s3_endpoint_url")
    @classmethod
    def validate_s3_endpoint(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned:
            return ""
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("S3_ENDPOINT_URL must be a valid http(s) URL")
        return cleaned

    @model_validator(mode="after")
    def validate_cross_fields(self) -> Settings:
        if self.max_upload_batch_bytes < self.max_upload_file_bytes:
            raise ValueError("MAX_UPLOAD_BATCH_BYTES must be >= MAX_UPLOAD_FILE_BYTES")
        if self.search_similarity_threshold < self.search_min_similarity_threshold:
            raise ValueError(
                "SEARCH_SIMILARITY_THRESHOLD must be >= SEARCH_MIN_SIMILARITY_THRESHOLD"
            )

        parsed_public = urlparse(self.public_base_url)
        host = (parsed_public.hostname or "").lower()
        if self.app_env in {"staging", "production"}:
            if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:  # noqa: S104
                raise ValueError(
                    "PUBLIC_BASE_URL cannot point to localhost/loopback in staging or production"
                )
            if "replace-with" in self.secret_key or "dev-insecure" in self.secret_key:
                raise ValueError("SECRET_KEY must be replaced with a secure value in production")
            if len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be at least 32 characters in production")
            if (
                self.token_encryption_key
                and (
                    "replace-with" in self.token_encryption_key
                    or "dev-insecure" in self.token_encryption_key
                )
            ):
                raise ValueError(
                    "TOKEN_ENCRYPTION_KEY must be replaced with a secure value in production"
                )

        if self.cookie_secure is None:
            self.cookie_secure = self.app_env in {"staging", "production"} or (
                parsed_public.scheme == "https"
            )
        return self

    @property
    def local_storage_root(self) -> Path:
        raw = Path(self.grabpic_local_storage_path).expanduser()
        if not raw.is_absolute():
            raw = _PROJECT_BASE_DIR / raw
        return raw.resolve(strict=False)

    @property
    def vision_models_root(self) -> Path:
        raw = Path(self.vision_models_dir).expanduser()
        if raw.is_absolute():
            return raw.resolve(strict=False)
        candidate = (_PROJECT_BASE_DIR / raw).resolve(strict=False)
        if candidate.exists():
            return candidate
        backend_candidate = (_BACKEND_ROOT / "vision_models").resolve(strict=False)
        if backend_candidate.exists():
            return backend_candidate
        return candidate

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def missing_s3_config_fields(self) -> list[str]:
        missing: list[str] = []
        if not self.s3_endpoint_url.strip():
            missing.append("S3_ENDPOINT_URL")
        if not self.s3_access_key_id.strip():
            missing.append("S3_ACCESS_KEY_ID")
        if not self.s3_secret_access_key.strip():
            missing.append("S3_SECRET_ACCESS_KEY")
        if not self.s3_bucket_name.strip():
            missing.append("S3_BUCKET_NAME")
        return missing

    @property
    def is_s3_configured(self) -> bool:
        return len(self.missing_s3_config_fields) == 0

    @property
    def fernet_key(self) -> bytes:
        """Derive a valid 32-byte URL-safe base64 key for Fernet AEAD token wrapping."""
        source = (self.token_encryption_key or self.secret_key).encode("utf-8")
        salt = hashlib.sha256(b"grabpic-event-token-wrapping-v1").digest()
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"grabpic-aead-key",
        )
        return base64.urlsafe_b64encode(hkdf.derive(source))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated Settings instance."""
    return Settings()
