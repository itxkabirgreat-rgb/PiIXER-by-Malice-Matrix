"""Domain exceptions for computer vision loading, preprocessing, detection, and embeddings."""

from __future__ import annotations

from typing import Any

from app.core.exceptions import AppError


class VisionError(AppError):
    """Base exception for local computer vision processing failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 500,
        error_code: str = "vision_error",
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code, error_code=error_code, details=details)
        self.retryable = retryable


class ModelUnavailableError(VisionError):
    """Raised when required local vision model weights cannot be loaded or worker is degraded."""

    def __init__(
        self,
        message: str = "Computer vision model is unavailable",
        *,
        error_code: str = "vision_model_unavailable",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=503,
            error_code=error_code,
            retryable=True,
            details=details,
        )


class ModelVerificationError(ModelUnavailableError):
    """Raised when model weights fail presence, checksum, license, or structural verification."""

    def __init__(
        self,
        message: str = "Vision model verification failed",
        *,
        error_code: str = "vision_model_verification_failed",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, details=details)


class ImageDecodeError(VisionError):
    """Raised when image bytes are empty, corrupt, or cannot be decoded safely."""

    def __init__(
        self,
        message: str = "Failed to decode image bytes",
        *,
        error_code: str = "image_decode_failed",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=422,
            error_code=error_code,
            retryable=False,
            details=details,
        )


class ImageValidationError(VisionError):
    """Raised when image format, dimensions, or pixel limits fail safety checks."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "image_validation_failed",
        status_code: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            retryable=False,
            details=details,
        )


class DecompressionBombError(ImageValidationError):
    """Raised when image dimensions or pixel count exceed decompression-bomb guards."""

    def __init__(
        self,
        message: str = "Image exceeds maximum allowed pixel or dimension limits",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            error_code="decompression_bomb",
            status_code=422,
            details=details,
        )


class FaceDetectionError(VisionError):
    """Raised when YuNet face detection execution fails."""

    def __init__(
        self,
        message: str = "Face detection execution failed",
        *,
        error_code: str = "face_detection_failed",
        status_code: int = 500,
        retryable: bool = True,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            retryable=retryable,
            details=details,
        )


class FaceAlignmentError(VisionError):
    """Raised when landmark validation or face alignment fails."""

    def __init__(
        self,
        message: str = "Face alignment failed",
        *,
        error_code: str = "face_alignment_failed",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=422,
            error_code=error_code,
            retryable=False,
            details=details,
        )


class FaceQualityError(VisionError):
    """Raised when a face crop fails conservative readability/quality checks."""

    def __init__(
        self,
        message: str = "Face quality check failed",
        *,
        error_code: str = "face_quality_rejected",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=422,
            error_code=error_code,
            retryable=False,
            details=details,
        )


class FaceEmbeddingError(VisionError):
    """Raised when embedding extraction or vector validation fails."""

    def __init__(
        self,
        message: str = "Face embedding extraction or validation failed",
        *,
        error_code: str = "face_embedding_failed",
        status_code: int = 500,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            retryable=retryable,
            details=details,
        )


class VectorSearchError(VisionError):
    """Raised when pgvector similarity search fails at runtime."""

    def __init__(
        self,
        message: str = "Vector similarity search failed",
        *,
        error_code: str = "vector_search_failed",
        status_code: int = 503,
        retryable: bool = True,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            retryable=retryable,
            details=details,
        )
