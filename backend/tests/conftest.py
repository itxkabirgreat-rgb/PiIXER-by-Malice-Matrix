"""Pytest fixtures backed by real PostgreSQL 17 + pgvector, Redis, and Moto HTTP S3."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import boto3
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from moto.server import ThreadedMotoServer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

os.environ["APP_ENV"] = "test"
_no_proxy_items = [p.strip() for p in os.environ.get("NO_PROXY", "").split(",") if p.strip()]
for _host in ("127.0.0.1", "localhost"):
    if _host not in _no_proxy_items:
        _no_proxy_items.append(_host)
os.environ["NO_PROXY"] = ",".join(_no_proxy_items)
os.environ["no_proxy"] = os.environ["NO_PROXY"]
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://grabpic:grabpic_dev_password@127.0.0.1:5432/grabpic_test",
)
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("PUBLIC_BASE_URL", "http://localhost:3000")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("INTERNAL_HEALTH_TOKEN", "test-internal-health-token")

from app.core.config import Settings, get_settings  # noqa: E402
from app.core.database import dispose_engine, get_session_factory  # noqa: E402
from app.main import create_app  # noqa: E402

TEST_DATABASE_URL = os.environ["DATABASE_URL"]


def pytest_asyncio_loop_factories():
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return None


@pytest.fixture(scope="session", autouse=True)
def apply_test_migrations() -> Iterator[None]:
    """Run Alembic migrations once against real PostgreSQL grabpic_test database."""
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("path_separator", "os")
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    get_settings.cache_clear()
    command.upgrade(alembic_cfg, "head")
    yield


@pytest.fixture(scope="session")
def moto_s3_endpoint() -> Iterator[str]:
    """Start an isolated local S3-compatible HTTP server for boto3 & presigned URL tests."""
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0)
    server.start()
    _host, port = server.get_host_and_port()
    endpoint = f"http://localhost:{port}"
    yield endpoint
    server.stop()


@pytest.fixture
def s3_test_bucket(moto_s3_endpoint: str) -> dict[str, str]:
    """Create a fresh isolated private bucket inside Moto S3 server."""
    import uuid

    from botocore.client import Config

    bucket = f"grabpic-test-{uuid.uuid4().hex[:12]}"
    client = boto3.client(
        "s3",
        endpoint_url=moto_s3_endpoint,
        aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key",
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )
    client.create_bucket(Bucket=bucket)
    return {
        "endpoint_url": moto_s3_endpoint,
        "access_key_id": "test-access-key",
        "secret_access_key": "test-secret-key",
        "bucket_name": bucket,
        "region": "us-east-1",
    }


@pytest.fixture
async def clean_db() -> AsyncIterator[None]:
    """Ensure clean PostgreSQL tables for each test."""
    get_settings.cache_clear()
    await dispose_engine()
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE audit_logs, storage_deletion_tasks, "
                "search_session_matches, search_sessions, faces, processing_jobs, "
                "upload_batch_items, photos, upload_batches, event_access_tokens, "
                "events, user_sessions, users RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()
    yield
    await dispose_engine()


@pytest.fixture
async def db_session(clean_db: None) -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


@pytest.fixture
def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    storage_dir = tmp_path / "grabpic_local_storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("GRABPIC_LOCAL_STORAGE_PATH", str(storage_dir))
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:3000")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("S3_ENDPOINT_URL", "")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "")
    monkeypatch.setenv("S3_BUCKET_NAME", "")
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
async def client(clean_db: None, test_settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(test_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
        yield ac
    await dispose_engine()


def csrf_headers(ac: AsyncClient) -> dict[str, str]:
    token = ac.cookies.get("grabpic_csrf", "")
    return {"X-CSRF-Token": token} if token else {}


async def register_and_login(
    ac: AsyncClient,
    *,
    name: str = "Test Organizer",
    email: str = "organizer@university.edu",
    password: str = "StrongPass123!",
) -> dict[str, Any]:
    resp = await ac.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": password},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()
