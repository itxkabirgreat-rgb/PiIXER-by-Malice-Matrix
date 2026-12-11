"""Gate A — Environment, infrastructure, configuration, and health endpoint checks."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from httpx import AsyncClient
from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings


def test_settings_rejects_invalid_database_url() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="sqlite:///./bad.db")


def test_settings_rejects_localhost_public_url_in_production() -> None:
    with pytest.raises(ValidationError, match="PUBLIC_BASE_URL"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="a" * 64,
            token_encryption_key="b" * 64,
            public_base_url="http://localhost:3000",
        )


def test_settings_rejects_placeholder_token_encryption_key_in_production() -> None:
    with pytest.raises(ValidationError, match="TOKEN_ENCRYPTION_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="a" * 64,
            token_encryption_key="replace-with-url-safe-base64-32-byte-fernet-key",
            public_base_url="https://grabpic.example.com",
        )


def test_settings_rejects_invalid_batch_vs_file_limit() -> None:
    with pytest.raises(ValidationError):
        Settings(max_upload_file_bytes=10_000_000, max_upload_batch_bytes=5_000_000)


def test_settings_reports_missing_s3_config_cleanly() -> None:
    cfg = Settings(
        s3_endpoint_url="",
        s3_access_key_id="",
        s3_secret_access_key="",
        s3_bucket_name="",
    )
    assert cfg.is_s3_configured is False
    assert set(cfg.missing_s3_config_fields) == {
        "S3_ENDPOINT_URL",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "S3_BUCKET_NAME",
    }


def test_docker_compose_yaml_valid_and_has_persistent_volumes() -> None:
    root = Path(__file__).resolve().parents[2]
    compose_path = root / "docker-compose.yml"
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    assert "services" in data
    for svc in ("postgres", "redis", "backend", "frontend", "nginx"):
        assert svc in data["services"]
    assert "volumes" in data
    for vol in ("postgres_data", "redis_data", "grabpic_local_storage"):
        assert vol in data["volumes"]
    backend_vols = data["services"]["backend"]["volumes"]
    assert any("grabpic_local_storage:" in str(v) for v in backend_vols)
    assert data["services"]["backend"]["build"]["context"] == "."
    assert data["services"]["frontend"]["build"]["context"] == "."


def test_nginx_config_defines_required_upstreams_and_limits() -> None:
    root = Path(__file__).resolve().parents[2]
    conf = (root / "infrastructure" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "client_max_body_size" in conf
    assert "location /api/" in conf
    assert "location /health" in conf
    assert "upstream grabpic_backend" in conf
    assert "upstream grabpic_frontend" in conf


async def test_postgres_and_pgvector_available(db_session: AsyncSession) -> None:
    one = (await db_session.execute(text("SELECT 1"))).scalar_one()
    assert one == 1
    ext = (
        await db_session.execute(text("SELECT extname FROM pg_extension WHERE extname='vector'"))
    ).scalar_one_or_none()
    assert ext == "vector"


async def test_redis_connectivity(test_settings: Settings) -> None:
    client = Redis.from_url(test_settings.redis_url, socket_connect_timeout=2)
    try:
        assert await client.ping() is True
    finally:
        await client.aclose()


async def test_health_endpoints(client: AsyncClient) -> None:
    pub = await client.get("/health")
    assert pub.status_code == 200
    body = pub.json()
    assert body["status"] == "ok"
    assert "secret" not in str(body).lower()
    assert "password" not in str(body).lower()

    unauth_internal = await client.get("/api/internal/health")
    assert unauth_internal.status_code == 403

    auth_internal = await client.get(
        "/api/internal/health",
        headers={"X-Internal-Token": "test-internal-health-token"},
    )
    assert auth_internal.status_code == 200
    deps = auth_internal.json()["dependencies"]
    assert deps["postgres"]["healthy"] is True
    assert deps["postgres"]["pgvector"] is True
    assert deps["redis"]["healthy"] is True
    assert deps["storage"]["local"]["healthy"] is True
