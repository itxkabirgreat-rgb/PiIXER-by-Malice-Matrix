"""Storage factory and provider registry."""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.core.exceptions import ValidationAppError
from app.services.storage.base import StorageBackend, StorageHealthStatus
from app.services.storage.local import LocalStorageBackend
from app.services.storage.s3 import S3CompatibleStorageBackend


class StorageRegistry:
    """Resolves configured storage backends without hardcoding a single provider."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        local_backend: StorageBackend | None = None,
        s3_backend: StorageBackend | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._backends: dict[str, StorageBackend] = {
            "local": local_backend or LocalStorageBackend(self.settings.local_storage_root),
            "s3": s3_backend
            or S3CompatibleStorageBackend(
                endpoint_url=self.settings.s3_endpoint_url,
                access_key_id=self.settings.s3_access_key_id,
                secret_access_key=self.settings.s3_secret_access_key,
                bucket_name=self.settings.s3_bucket_name,
                region=self.settings.s3_region,
                presigned_upload_ttl=self.settings.s3_presigned_upload_ttl_seconds,
                presigned_download_ttl=self.settings.s3_presigned_download_ttl_seconds,
            ),
        }

    def get_backend(self, provider: str) -> StorageBackend:
        normalized = provider.strip().lower()
        backend = self._backends.get(normalized)
        if backend is None:
            raise ValidationAppError(
                f"Unsupported storage provider: {provider}",
                error_code="invalid_storage_provider",
            )
        return backend

    def check_health(self, provider: str) -> StorageHealthStatus:
        return self.get_backend(provider).health_check()

    def check_all_health(self) -> list[StorageHealthStatus]:
        return [self._backends["local"].health_check(), self._backends["s3"].health_check()]
