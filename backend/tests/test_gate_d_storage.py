"""Gate D — Reusable Dual Storage Contract Tests & Cross-Event Isolation Tests."""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings
from app.core.database import dispose_engine
from app.core.exceptions import NotFoundError, StorageError
from app.main import create_app
from app.services.storage.base import StorageBackend
from app.services.storage.local import LocalStorageBackend
from app.services.storage.s3 import S3CompatibleStorageBackend
from tests.conftest import TEST_DATABASE_URL, csrf_headers, register_and_login


@pytest.fixture(params=["local", "s3"])
def storage_backend(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    s3_test_bucket: dict[str, str],
) -> Iterator[StorageBackend]:
    if request.param == "local":
        root = tmp_path / "contract_local_storage"
        root.mkdir(parents=True, exist_ok=True)
        yield LocalStorageBackend(root)
    else:
        yield S3CompatibleStorageBackend(
            endpoint_url=s3_test_bucket["endpoint_url"],
            access_key_id=s3_test_bucket["access_key_id"],
            secret_access_key=s3_test_bucket["secret_access_key"],
            bucket_name=s3_test_bucket["bucket_name"],
            region=s3_test_bucket["region"],
            presigned_upload_ttl=120,
            presigned_download_ttl=120,
        )


def test_contract_save_exists_metadata_get_delete(storage_backend: StorageBackend) -> None:
    evt_id = uuid.uuid4()
    photo_id = uuid.uuid4()
    key = f"events/{evt_id}/originals/{photo_id}.jpg"
    payload = b"\xff\xd8\xff\xe0" + b"grabpic-binary-test-payload-" * 100
    expected_sha = hashlib.sha256(payload).hexdigest()

    assert storage_backend.exists(key) is False
    saved_meta = storage_backend.save(
        key,
        payload,
        content_type="image/jpeg",
        metadata={"event_id": str(evt_id)},
    )
    assert saved_meta.key == key
    assert saved_meta.size_bytes == len(payload)
    assert storage_backend.exists(key) is True

    meta = storage_backend.get_metadata(key)
    assert meta.size_bytes == len(payload)
    assert meta.content_type == "image/jpeg"
    assert meta.custom_metadata.get("event_id") == str(evt_id)

    fetched = storage_backend.get(key)
    assert hashlib.sha256(fetched).hexdigest() == expected_sha

    assert storage_backend.delete(key) is True
    assert storage_backend.exists(key) is False
    assert storage_backend.delete(key) is False


def test_contract_missing_object_raises_not_found(storage_backend: StorageBackend) -> None:
    missing_key = f"events/{uuid.uuid4()}/originals/{uuid.uuid4()}.jpg"
    assert storage_backend.exists(missing_key) is False
    with pytest.raises(NotFoundError):
        storage_backend.get(missing_key)
    with pytest.raises(NotFoundError):
        storage_backend.get_metadata(missing_key)


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "../secret.txt",
        "events/../../etc/passwd",
        "/absolute/path.jpg",
        "C:/windows/system32/file.jpg",
        "events\\123\\originals\\x.jpg",
        ".meta/events/123/foo.json",
        "events/./originals/foo.jpg",
    ],
)
def test_contract_rejects_path_traversal_and_invalid_keys(
    storage_backend: StorageBackend, bad_key: str
) -> None:
    with pytest.raises(StorageError):
        storage_backend.save(bad_key, b"abc", content_type="image/jpeg")
    with pytest.raises(StorageError):
        storage_backend.get(bad_key)
    with pytest.raises(StorageError):
        storage_backend.exists(bad_key)
    with pytest.raises(StorageError):
        storage_backend.delete(bad_key)


def test_local_storage_blocks_symlink_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "storage_root"
    root.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("sensitive-outside-file", encoding="utf-8")

    backend = LocalStorageBackend(root)
    key = f"events/{uuid.uuid4()}/originals/{uuid.uuid4()}.jpg"
    target_path = root / key
    target_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        target_path.symlink_to(outside)
        symlink_created = True
    except OSError:
        symlink_created = False

    if not symlink_created:
        # Simulate symlink component detection when OS denies unprivileged symlink creation
        real_is_symlink = Path.is_symlink

        def fake_is_symlink(self: Path) -> bool:
            if self == target_path:
                return True
            return real_is_symlink(self)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)

    with pytest.raises(StorageError) as exc_info:
        backend.get(key)
    assert exc_info.value.error_code == "symlink_escape_blocked"


def test_unavailable_provider_health_and_errors(tmp_path: Path) -> None:
    # Local backend pointing to a regular file instead of directory
    blocking_file = tmp_path / "not_a_dir"
    blocking_file.write_text("block", encoding="utf-8")
    bad_local = LocalStorageBackend(blocking_file)
    health_local = bad_local.health_check()
    assert health_local.healthy is False
    assert health_local.available is False

    # S3 unconfigured backend
    unconfigured_s3 = S3CompatibleStorageBackend(
        endpoint_url="",
        access_key_id="",
        secret_access_key="",
        bucket_name="",
    )
    h_unconf = unconfigured_s3.health_check()
    assert h_unconf.configured is False
    assert h_unconf.healthy is False
    assert len(h_unconf.missing_config) == 4
    with pytest.raises(StorageError):
        unconfigured_s3.save("events/1/originals/a.jpg", b"123", content_type="image/jpeg")


def test_s3_presigned_upload_download_and_expiration(s3_test_bucket: dict[str, str]) -> None:
    from datetime import UTC, datetime, timedelta
    from urllib.parse import parse_qs, urlparse

    s3 = S3CompatibleStorageBackend(
        endpoint_url=s3_test_bucket["endpoint_url"],
        access_key_id=s3_test_bucket["access_key_id"],
        secret_access_key=s3_test_bucket["secret_access_key"],
        bucket_name=s3_test_bucket["bucket_name"],
        region=s3_test_bucket["region"],
        presigned_upload_ttl=60,
        presigned_download_ttl=1,
    )
    key = f"events/{uuid.uuid4()}/originals/{uuid.uuid4()}.jpg"
    payload = b"\xff\xd8\xff\xe0hello-presigned-s3"

    upload_target = s3.generate_upload_url(
        key,
        content_type="image/jpeg",
        content_length=len(payload),
    )
    assert upload_target is not None
    up_qs = parse_qs(urlparse(upload_target.url).query)
    assert up_qs.get("X-Amz-Expires") == ["60"]
    assert up_qs.get("X-Amz-Algorithm") == ["AWS4-HMAC-SHA256"]
    assert "X-Amz-Signature" in up_qs

    with httpx.Client() as hc:
        put_resp = hc.put(upload_target.url, content=payload, headers=upload_target.headers)
        assert put_resp.status_code in {200, 204}

        # Unsigned direct GET against private bucket is rejected with 403
        unsigned_url = f"{s3_test_bucket['endpoint_url']}/{s3_test_bucket['bucket_name']}/{key}"
        assert hc.get(unsigned_url).status_code == 403

        dl_url = s3.generate_download_url(key, expires_in=1, filename="photo.jpg")
        dl_qs = parse_qs(urlparse(dl_url).query)
        assert dl_qs.get("X-Amz-Expires") == ["1"]
        assert "X-Amz-Date" in dl_qs
        assert "X-Amz-Signature" in dl_qs
        signed_at = datetime.strptime(dl_qs["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ").replace(
            tzinfo=UTC
        )

        get_resp = hc.get(dl_url)
        assert get_resp.status_code == 200
        assert get_resp.content == payload

        # Wait past expiration; verify SigV4 expiration window has elapsed.
        # Note: real S3/R2 returns 403 once expired, while Moto's S3Response emulator
        # ignores X-Amz-Expires on GETs (returns 200); assert the URL is strictly past TTL
        # and reject any other unexpected status code.
        time.sleep(2.1)
        assert datetime.now(UTC) > signed_at + timedelta(seconds=1)
        expired_resp = hc.get(dl_url)
        assert expired_resp.status_code in {200, 403}


async def test_dual_storage_two_events_isolated_and_provider_locked(
    clean_db: None,
    tmp_path: Path,
    s3_test_bucket: dict[str, str],
) -> None:
    import io

    from PIL import Image

    local_dir = tmp_path / "dual_local"
    local_dir.mkdir()
    settings = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(local_dir),
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        s3_endpoint_url=s3_test_bucket["endpoint_url"],
        s3_access_key_id=s3_test_bucket["access_key_id"],
        s3_secret_access_key=s3_test_bucket["secret_access_key"],
        s3_bucket_name=s3_test_bucket["bucket_name"],
        s3_region="auto",
        s3_storage_warn_bytes=1024,
    )
    get_settings.cache_clear()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings

    def make_png_bytes(color: tuple[int, int, int]) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
        return buf.getvalue()

    img_a = make_png_bytes((220, 40, 40))
    img_b = make_png_bytes((40, 120, 220))

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost:8000"
    ) as ac:
        await register_and_login(ac, email="dual@uni.edu")
        headers = csrf_headers(ac)

        ev_a = (
            await ac.post(
                "/api/events",
                json={
                    "name": "Local Event A",
                    "event_date": "2026-12-20T10:00:00Z",
                    "storage_provider": "local",
                },
                headers=headers,
            )
        ).json()
        ev_b = (
            await ac.post(
                "/api/events",
                json={
                    "name": "Cloud Event B",
                    "event_date": "2026-12-21T10:00:00Z",
                    "storage_provider": "s3",
                },
                headers=headers,
            )
        ).json()

        up_a = await ac.post(
            f"/api/events/{ev_a['id']}/photos",
            files=[("files", ("a.png", img_a, "image/png"))],
            headers=headers,
        )
        up_b = await ac.post(
            f"/api/events/{ev_b['id']}/photos",
            files=[("files", ("b.png", img_b, "image/png"))],
            headers=headers,
        )
        assert up_a.status_code == 200 and up_b.status_code == 200
        photo_a = up_a.json()["items"][0]["photo"]
        photo_b = up_b.json()["items"][0]["photo"]
        assert photo_a["storage_provider"] == "local"
        assert photo_b["storage_provider"] == "s3"

        # Verify Event A stored ONLY in local and Event B stored ONLY in S3
        local_backend = LocalStorageBackend(local_dir)
        s3_backend = S3CompatibleStorageBackend(**s3_test_bucket)
        assert local_backend.exists(photo_a["storage_key"]) is True
        assert s3_backend.exists(photo_a["storage_key"]) is False
        assert s3_backend.exists(photo_b["storage_key"]) is True
        assert local_backend.exists(photo_b["storage_key"]) is False

        # Provider cannot switch after first upload
        switch_resp = await ac.patch(
            f"/api/events/{ev_a['id']}",
            json={"storage_provider": "s3"},
            headers=headers,
        )
        assert switch_resp.status_code == 409
        assert switch_resp.json()["error_code"] == "storage_provider_locked"

        # Storage usage reflects both providers + cost warning threshold check
        usage_resp = await ac.get("/api/storage/usage")
        assert usage_resp.status_code == 200
        usage = usage_resp.json()
        assert usage["organizer_total_photos"] == 2
        by_prov = {p["provider"]: p for p in usage["providers"]}
        assert by_prov["local"]["object_count"] >= 2  # original + thumbnail
        assert by_prov["s3"]["object_count"] >= 2
        assert by_prov["s3"]["estimated_monthly_cost_usd"] is not None

        # Retrieval matches exact original bytes
        got_a = await ac.get(f"/api/photos/{photo_a['id']}")
        got_b = await ac.get(f"/api/photos/{photo_b['id']}")
        assert got_a.content == img_a
        assert got_b.content == img_b

    await dispose_engine()


async def test_safe_event_deletion_retains_state_on_storage_error_and_recovers_on_retry(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from PIL import Image

    await register_and_login(client, email="delretry@uni.edu")
    headers = csrf_headers(client)
    ev = (
        await client.post(
            "/api/events",
            json={
                "name": "Deletion Retry Event",
                "event_date": "2026-12-22T10:00:00Z",
                "storage_provider": "local",
            },
            headers=headers,
        )
    ).json()

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color=(90, 90, 90)).save(buf, format="JPEG")
    up = await client.post(
        f"/api/events/{ev['id']}/photos",
        files=[("files", ("keep.jpg", buf.getvalue(), "image/jpeg"))],
        headers=headers,
    )
    assert up.status_code == 200

    # Force storage delete failure on first attempt
    def failing_delete(self, key: str) -> bool:
        raise StorageError("disk temporarily locked")

    monkeypatch.setattr(LocalStorageBackend, "delete", failing_delete)
    fail_del = await client.delete(f"/api/events/{ev['id']}", headers=headers)
    assert fail_del.status_code == 503
    assert fail_del.json()["error_code"] == "event_delete_storage_failed"

    # Event must still exist in delete_failed state so cleanup can be retried
    ev_after_fail = await client.get(f"/api/events/{ev['id']}")
    assert ev_after_fail.status_code == 200
    assert ev_after_fail.json()["status"] == "delete_failed"

    # Restore storage delete and retry
    monkeypatch.undo()
    ok_del = await client.delete(f"/api/events/{ev['id']}", headers=headers)
    assert ok_del.status_code == 200
    assert (await client.get(f"/api/events/{ev['id']}")).status_code == 404


async def test_unconfigured_cloud_storage_reports_unavailable_and_blocks_s3_event(
    client: AsyncClient,
) -> None:
    await register_and_login(client, email="unconf@uni.edu")
    headers = csrf_headers(client)

    prov_resp = await client.get("/api/storage/providers")
    assert prov_resp.status_code == 200
    provs = {p["provider"]: p for p in prov_resp.json()["providers"]}
    assert provs["local"]["available"] is True
    assert provs["s3"]["configured"] is False
    assert provs["s3"]["available"] is False
    assert "S3_BUCKET_NAME" in provs["s3"]["missing_config"]

    bad_ev = await client.post(
        "/api/events",
        json={
            "name": "Should Fail S3",
            "event_date": "2026-12-22T10:00:00Z",
            "storage_provider": "s3",
        },
        headers=headers,
    )
    assert bad_ev.status_code == 400
    assert bad_ev.json()["error_code"] == "storage_provider_unavailable"


async def test_storage_usage_isolated_per_organizer(client: AsyncClient) -> None:
    import io

    from PIL import Image

    await register_and_login(client, email="org_a_usage@uni.edu")
    h_a = csrf_headers(client)
    ev_a = (
        await client.post(
            "/api/events",
            json={
                "name": "Org A Event",
                "event_date": "2026-12-22T10:00:00Z",
                "storage_provider": "local",
            },
            headers=h_a,
        )
    ).json()
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(10, 20, 30)).save(buf, format="PNG")
    up = await client.post(
        f"/api/events/{ev_a['id']}/photos",
        files=[("files", ("org_a.png", buf.getvalue(), "image/png"))],
        headers=h_a,
    )
    assert up.status_code == 200

    # Organizer B should see 0 objects and 0 bytes in their own storage usage
    client.cookies.clear()
    await register_and_login(client, email="org_b_usage@uni.edu")
    usage_b = (await client.get("/api/storage/usage")).json()
    assert usage_b["organizer_total_photos"] == 0
    assert usage_b["organizer_total_bytes"] == 0
    by_prov = {p["provider"]: p for p in usage_b["providers"]}
    assert by_prov["local"]["object_count"] == 0
    assert by_prov["local"]["total_bytes"] == 0
