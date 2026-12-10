"""Domain exceptions mapped cleanly to HTTP responses without leaking internals."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base application exception with safe HTTP code and machine error code."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        error_code: str = "bad_request",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details or {}


class AuthenticationError(AppError):
    def __init__(self, message: str = "Authentication required", error_code: str = "unauthorized"):
        super().__init__(message, status_code=401, error_code=error_code)


class AuthorizationError(AppError):
    def __init__(self, message: str = "Access denied", error_code: str = "forbidden"):
        super().__init__(message, status_code=403, error_code=error_code)


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found", error_code: str = "not_found"):
        super().__init__(message, status_code=404, error_code=error_code)


class ConflictError(AppError):
    def __init__(
        self,
        message: str = "Resource conflict",
        error_code: str = "conflict",
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message, status_code=409, error_code=error_code, details=details)


class ValidationAppError(AppError):
    def __init__(
        self,
        message: str,
        error_code: str = "validation_error",
        status_code: int = 422,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message, status_code=status_code, error_code=error_code, details=details)


class StorageError(AppError):
    def __init__(
        self,
        message: str = "Storage operation failed",
        error_code: str = "storage_error",
        status_code: int = 503,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message, status_code=status_code, error_code=error_code, details=details)


class ServiceUnavailableError(AppError):
    def __init__(
        self,
        message: str = "Required service is unavailable",
        error_code: str = "service_unavailable",
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message, status_code=503, error_code=error_code, details=details)
