"""S3-compatible private object storage backend (Cloudflare R2 primary target)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, TypeVar

import boto3
from botocore.client import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.exceptions import NotFoundError, StorageError
from app.services.storage.base import (
    DownloadAccessDescriptor,
    PresignedUploadTarget,
    StorageBackend,
    StorageHealthStatus,
    StorageUsageStats,
    StoredObjectMetadata,
)
from app.services.storage.keys import validate_storage_key

T = TypeVar("T")


def _extract_http_code(exc: ClientError) -> int | None:
    meta = exc.response.get("ResponseMetadata", {})
    code = meta.get("HTTPStatusCode")
    return int(code) if isinstance(code, int) else None


def _extract_aws_code(exc: ClientError) -> str:
    err = exc.response.get("Error", {})
    return str(err.get("Code", ""))


class S3CompatibleStorageBackend(StorageBackend):
    """Private S3-compatible bucket backend supporting Cloudflare R2 and standard S3 endpoints."""

    provider_name = "s3"

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key_id: str,
        secret_access_key: str,
        bucket_name: str,
        region: str = "auto",
        presigned_upload_ttl: int = 600,
        presigned_download_ttl: int = 300,
        max_retries: int = 3,
        client: Any | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url.strip().rstrip("/")
        self.access_key_id = access_key_id.strip()
        self.secret_access_key = secret_access_key.strip()
        self.bucket_name = bucket_name.strip()
        self.region = (region or "auto").strip()
        self.presigned_upload_ttl = presigned_upload_ttl
        self.presigned_download_ttl = presigned_download_ttl
        self.max_retries = max_retries
        self._injected_client = client
        self._client_instance: Any | None = client

    @property
    def missing_config_fields(self) -> list[str]:
        missing: list[str] = []
        if not self.endpoint_url:
            missing.append("S3_ENDPOINT_URL")
        if not self.access_key_id:
            missing.append("S3_ACCESS_KEY_ID")
        if not self.secret_access_key:
            missing.append("S3_SECRET_ACCESS_KEY")
        if not self.bucket_name:
            missing.append("S3_BUCKET_NAME")
        return missing

    @property
    def is_configured(self) -> bool:
        return self._injected_client is not None or len(self.missing_config_fields) == 0

    def _get_client(self) -> Any:
        if not self.is_configured:
            raise StorageError(
                "Cloud storage is not configured",
                error_code="s3_not_configured",
                status_code=503,
                details={"missing_config": self.missing_config_fields},
            )
        if self._client_instance is None:
            self._client_instance = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key_id,
                aws_secret_access_key=self.secret_access_key,
                region_name=self.region,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    retries={"max_attempts": self.max_retries, "mode": "standard"},
                ),
            )
        return self._client_instance

    def _run_with_retry(self, op_name: str, fn: Callable[[], T]) -> T:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                return fn()
            except ClientError as exc:
                http_code = _extract_http_code(exc)
                aws_code = _extract_aws_code(exc)
                if aws_code in {"NoSuchKey", "404", "NotFound"} or http_code == 404:
                    raise NotFoundError(
                        "Stored cloud object not found",
                        error_code="object_not_found",
                    ) from exc
                if http_code in {429, 500, 502, 503, 504} and attempt < self.max_retries - 1:
                    last_exc = exc
                    time.sleep(0.05 * (2**attempt))
                    continue
                raise StorageError(
                    f"Cloud storage {op_name} failed ({aws_code or http_code or 'client_error'})",
                    error_code="s3_operation_failed",
                    status_code=502 if http_code in {400, 403} else 503,
                ) from exc
            except BotoCoreError as exc:
                last_exc = exc
                if attempt < self.max_retries - 1:
                    time.sleep(0.05 * (2**attempt))
                    continue
                raise StorageError(
                    f"Cloud storage {op_name} connection failure ({exc.__class__.__name__})",
                    error_code="s3_unavailable",
                    status_code=503,
                ) from exc
        raise StorageError(
            f"Cloud storage {op_name} failed after retries",
            error_code="s3_unavailable",
            status_code=503,
        ) from last_exc

    def health_check(self) -> StorageHealthStatus:
        missing = self.missing_config_fields
        if not self.is_configured:
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=False,
                available=False,
                healthy=False,
                message="Cloud storage is not configured; set missing environment variables.",
                missing_config=missing,
            )

        try:
            client = self._get_client()
            client.head_bucket(Bucket=self.bucket_name)
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=True,
                available=True,
                healthy=True,
                message="Private S3-compatible bucket reachable",
                details={"bucket": self.bucket_name, "region": self.region},
            )
        except ClientError as exc:
            aws_code = _extract_aws_code(exc)
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=True,
                available=False,
                healthy=False,
                message=f"Cloud bucket health check failed ({aws_code or 'ClientError'})",
                details={"bucket": self.bucket_name},
            )
        except BotoCoreError as exc:
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=True,
                available=False,
                healthy=False,
                message=f"Cloud endpoint unreachable ({exc.__class__.__name__})",
                details={"bucket": self.bucket_name},
            )

    def save(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> StoredObjectMetadata:
        validated = validate_storage_key(key)
        client = self._get_client()
        clean_meta = {str(k): str(v) for k, v in (metadata or {}).items()}

        def _put() -> dict[str, Any]:
            return client.put_object(
                Bucket=self.bucket_name,
                Key=validated,
                Body=data,
                ContentType=content_type,
                Metadata=clean_meta,
            )

        resp = self._run_with_retry("put_object", _put)
        etag = str(resp.get("ETag", "")).strip('"') or None
        return StoredObjectMetadata(
            key=validated,
            size_bytes=len(data),
            content_type=content_type,
            etag=etag,
            custom_metadata=clean_meta,
        )

    def get(self, key: str) -> bytes:
        validated = validate_storage_key(key)
        client = self._get_client()

        def _get() -> bytes:
            resp = client.get_object(Bucket=self.bucket_name, Key=validated)
            body = resp["Body"]
            try:
                return body.read()
            finally:
                body.close()

        return self._run_with_retry("get_object", _get)

    def delete(self, key: str) -> bool:
        validated = validate_storage_key(key)
        existed = self.exists(validated)
        client = self._get_client()
        self._run_with_retry(
            "delete_object",
            lambda: client.delete_object(Bucket=self.bucket_name, Key=validated),
        )
        return existed

    def exists(self, key: str) -> bool:
        validated = validate_storage_key(key)
        client = self._get_client()
        try:
            client.head_object(Bucket=self.bucket_name, Key=validated)
            return True
        except ClientError as exc:
            http_code = _extract_http_code(exc)
            aws_code = _extract_aws_code(exc)
            if aws_code in {"NoSuchKey", "404", "NotFound"} or http_code == 404:
                return False
            raise StorageError(
                f"Cloud existence check failed ({aws_code or http_code})",
                error_code="s3_operation_failed",
                status_code=503,
            ) from exc
        except BotoCoreError as exc:
            raise StorageError(
                f"Cloud existence check connection error ({exc.__class__.__name__})",
                error_code="s3_unavailable",
                status_code=503,
            ) from exc

    def get_metadata(self, key: str) -> StoredObjectMetadata:
        validated = validate_storage_key(key)
        client = self._get_client()
        resp = self._run_with_retry(
            "head_object",
            lambda: client.head_object(Bucket=self.bucket_name, Key=validated),
        )
        return StoredObjectMetadata(
            key=validated,
            size_bytes=int(resp.get("ContentLength", 0)),
            content_type=str(resp.get("ContentType", "application/octet-stream")),
            etag=str(resp.get("ETag", "")).strip('"') or None,
            last_modified=resp.get("LastModified"),
            custom_metadata={str(k): str(v) for k, v in (resp.get("Metadata") or {}).items()},
        )

    def generate_upload_url(
        self,
        key: str,
        *,
        content_type: str,
        content_length: int,
        expires_in: int | None = None,
    ) -> PresignedUploadTarget:
        validated = validate_storage_key(key)
        client = self._get_client()
        ttl = expires_in or self.presigned_upload_ttl
        try:
            url = client.generate_presigned_url(
                ClientMethod="put_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": validated,
                    "ContentType": content_type,
                    "ContentLength": content_length,
                },
                ExpiresIn=ttl,
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError(
                f"Failed to generate presigned upload URL ({exc.__class__.__name__})",
                error_code="s3_presign_failed",
                status_code=503,
            ) from exc

        return PresignedUploadTarget(
            url=url,
            method="PUT",
            headers={"Content-Type": content_type},
            key=validated,
            expires_in_seconds=ttl,
        )

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in: int | None = None,
        filename: str | None = None,
    ) -> str:
        validated = validate_storage_key(key)
        client = self._get_client()
        ttl = expires_in or self.presigned_download_ttl
        params: dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": validated,
        }
        if filename:
            safe_name = filename.replace('"', "").replace("\n", "").replace("\r", "")
            params["ResponseContentDisposition"] = f'inline; filename="{safe_name}"'
        try:
            return str(
                client.generate_presigned_url(
                    ClientMethod="get_object",
                    Params=params,
                    ExpiresIn=ttl,
                )
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError(
                f"Failed to generate presigned download URL ({exc.__class__.__name__})",
                error_code="s3_presign_failed",
                status_code=503,
            ) from exc

    def generate_download_access(
        self,
        key: str,
        *,
        expires_in: int | None = None,
        filename: str | None = None,
    ) -> DownloadAccessDescriptor:
        ttl = expires_in or self.presigned_download_ttl
        url = self.generate_download_url(key, expires_in=ttl, filename=filename)
        return DownloadAccessDescriptor(
            mode="presigned",
            url=url,
            key=validate_storage_key(key),
            expires_in_seconds=ttl,
        )

    def calculate_usage(self, prefix: str = "") -> StorageUsageStats:
        if not self.is_configured:
            return StorageUsageStats(provider=self.provider_name, object_count=0, total_bytes=0)

        clean_prefix = validate_storage_key(prefix.rstrip("/")) + "/" if prefix else ""
        client = self._get_client()
        paginator = client.get_paginator("list_objects_v2")
        count = 0
        total_bytes = 0

        def _scan() -> None:
            nonlocal count, total_bytes
            kwargs: dict[str, Any] = {"Bucket": self.bucket_name}
            if clean_prefix:
                kwargs["Prefix"] = clean_prefix
            for page in paginator.paginate(**kwargs):
                for obj in page.get("Contents", []):
                    count += 1
                    total_bytes += int(obj.get("Size", 0))

        self._run_with_retry("list_objects_v2", _scan)
        return StorageUsageStats(
            provider=self.provider_name,
            object_count=count,
            total_bytes=total_bytes,
        )
