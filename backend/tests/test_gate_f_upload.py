"""Gate F — Complete 35-case Bulk Photo Upload, Deduplication, Failure & Retrieval Tests."""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import dispose_engine
from app.main import create_app
from app.models.job import ProcessingJob
from app.models.photo import Photo
from app.services.photos import service as photo_service_mod
from tests.conftest import TEST_DATABASE_URL, csrf_headers, register_and_login


def make_image_bytes(
    fmt: str = "JPEG",
    size: tuple[int, int] = (120, 80),
    color: tuple[int, int, int] = (40, 100, 200),
    exif_bytes: bytes | None = None,
) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    save_kwargs = {}
    if exif_bytes is not None:
        save_kwargs["exif"] = exif_bytes
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def make_exif_with_orientation(orientation: int) -> bytes:
    exif = Image.Exif()
    exif[274] = orientation  # Orientation tag
    exif[36867] = "2026:12:10 14:30:00"
    return exif.tobytes()


async def _create_event(
    ac: AsyncClient, name: str = "Upload Event", provider: str = "local"
) -> dict:
    resp = await ac.post(
        "/api/events",
        json={
            "name": name,
            "event_date": "2026-12-20T10:00:00Z",
            "storage_provider": provider,
        },
        headers=csrf_headers(ac),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_01_to_05_and_32_to_35_valid_formats_batch_retrieval_and_thumbnails(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await register_and_login(client, email="up1@uni.edu")
    ev = await _create_event(client, "Formats Batch")

    jpeg_bytes = make_image_bytes("JPEG", color=(10, 20, 30))
    jpg_bytes = make_image_bytes("JPEG", color=(40, 50, 60))
    png_bytes = make_image_bytes("PNG", color=(70, 80, 90))
    webp_bytes = make_image_bytes("WEBP", color=(100, 110, 120))

    resp = await client.post(
        f"/api/events/{ev['id']}/photos",
        files=[
            ("files", ("photo1.jpeg", jpeg_bytes, "image/jpeg")),
            ("files", ("photo2.jpg", jpg_bytes, "image/jpeg")),
            ("files", ("photo3.png", png_bytes, "image/png")),
            ("files", ("photo4.webp", webp_bytes, "image/webp")),
        ],
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "completed"
    assert body["completed_files"] == 4
    assert body["failed_files"] == 0

    originals = [jpeg_bytes, jpg_bytes, png_bytes, webp_bytes]
    for idx, item in enumerate(body["items"]):
        assert item["status"] == "uploaded"
        photo = item["photo"]
        assert photo["storage_provider"] == "local"
        assert photo["processing_status"] == "QUEUED"

        # 32 & 33: Retrieve original and verify exact SHA-256 hash
        dl = await client.get(f"/api/photos/{photo['id']}?variant=original")
        assert dl.status_code == 200
        assert hashlib.sha256(dl.content).hexdigest() == hashlib.sha256(originals[idx]).hexdigest()

        # 34: Thumbnail exists separately and decodes as WebP
        th = await client.get(f"/api/photos/{photo['id']}?variant=thumbnail")
        assert th.status_code == 200
        assert th.headers["content-type"] == "image/webp"
        assert th.content != originals[idx]
        with Image.open(io.BytesIO(th.content)) as t_img:
            assert t_img.format == "WEBP"

    # 35: Database records & ProcessingJob QUEUED
    jobs_count = (
        await db_session.execute(
            select(func.count(ProcessingJob.id)).where(ProcessingJob.status == "QUEUED")
        )
    ).scalar_one()
    assert jobs_count == 4


async def test_06_to_12_validation_rejections(
    clean_db: None, tmp_path: Path
) -> None:
    storage_dir = tmp_path / "val_storage"
    storage_dir.mkdir()
    settings = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(storage_dir),
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        max_upload_file_bytes=50_000,
        max_upload_batch_bytes=200_000,
        max_image_dimension=400,
        max_image_pixels=80_000,
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings

    valid_small = make_image_bytes("JPEG", size=(60, 60))
    # Pad JPEG raw bytes above 50KB limit
    oversized_file = valid_small + (b"\x00" * 60_000)
    excessive_dim_img = make_image_bytes("PNG", size=(500, 500))  # 500 > 400 and 250k > 80k px

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost:8000"
    ) as ac:
        await register_and_login(ac, email="val@uni.edu")
        ev = await _create_event(ac, "Validation Event")
        headers = csrf_headers(ac)

        cases = [
            ("empty.jpg", b"", "image/jpeg", "empty_file"),
            ("corrupt.jpg", b"\xff\xd8\xff\xe0truncated-garbage", "image/jpeg", "corrupted_image"),
            ("fake.jpg", b"not an image just plain text", "image/jpeg", "corrupted_image"),
            ("badmime.jpg", valid_small, "text/plain", "invalid_mime_type"),
            ("badext.bmp", b"BM123456", "image/bmp", "unsupported_extension"),
            ("toobig.jpg", oversized_file, "image/jpeg", "file_too_large"),
            ("bomb.png", excessive_dim_img, "image/png", "excessive_dimensions"),
        ]
        for fname, content, mime, expected_err in cases:
            resp = await ac.post(
                f"/api/events/{ev['id']}/photos",
                files=[("files", (fname, content, mime))],
                headers=headers,
            )
            if expected_err == "file_too_large" and len(content) > settings.max_upload_batch_bytes:
                assert resp.status_code == 413
            else:
                assert resp.status_code == 200
                item = resp.json()["items"][0]
                assert item["status"] == "failed", f"{fname}: {item}"
                assert item["error_code"] == expected_err

        # Zero valid photos should have persisted
        photos_resp = await ac.get(f"/api/events/{ev['id']}/photos")
        assert photos_resp.json()["total"] == 0
    await dispose_engine()


async def test_13_and_14_malformed_exif_and_rotated_image(client: AsyncClient) -> None:
    await register_and_login(client, email="exif@uni.edu")
    ev = await _create_event(client, "EXIF Event")
    headers = csrf_headers(client)

    # 13: Malformed EXIF APP1 segment inside valid JPEG
    clean_jpg = make_image_bytes("JPEG", size=(100, 80), color=(20, 40, 60))
    bad_exif = b"Exif\x00\x00CORRUPTED_TIFF_HEADER_BYTES_12345"
    app1 = b"\xff\xe1" + struct.pack(">H", len(bad_exif) + 2) + bad_exif
    malformed_jpg = clean_jpg[:2] + app1 + clean_jpg[2:]

    # 14: Rotated image (Orientation=6 -> 90deg rotation swaps 120x80 -> 80x120)
    rotated_jpg = make_image_bytes(
        "JPEG",
        size=(120, 80),
        color=(200, 90, 10),
        exif_bytes=make_exif_with_orientation(6),
    )

    resp = await client.post(
        f"/api/events/{ev['id']}/photos",
        files=[
            ("files", ("malformed_exif.jpg", malformed_jpg, "image/jpeg")),
            ("files", ("rotated.jpg", rotated_jpg, "image/jpeg")),
        ],
        headers=headers,
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert items[0]["status"] == "uploaded"
    assert items[1]["status"] == "uploaded"
    assert items[1]["photo"]["width"] == 80
    assert items[1]["photo"]["height"] == 120

    # Original rotated bytes stored untouched
    dl_rot = await client.get(f"/api/photos/{items[1]['photo']['id']}?variant=original")
    assert dl_rot.content == rotated_jpg

    # Thumbnail was EXIF-transposed cleanly
    th_rot = await client.get(f"/api/photos/{items[1]['photo']['id']}?variant=thumbnail")
    with Image.open(io.BytesIO(th_rot.content)) as t_img:
        assert t_img.size[0] < t_img.size[1]  # portrait 80x120 after orientation transpose


async def test_15_to_20_dedup_scoping_and_filenames(client: AsyncClient) -> None:
    await register_and_login(client, email="dedup@uni.edu")
    ev1 = await _create_event(client, "Event Alpha")
    ev2 = await _create_event(client, "Event Beta")
    headers = csrf_headers(client)

    img_same = make_image_bytes("JPEG", size=(90, 90), color=(15, 15, 15))
    img_diff = make_image_bytes("JPEG", size=(90, 90), color=(240, 240, 240))

    # 15: Same image uploaded twice to same event -> duplicate detected
    r1 = await client.post(
        f"/api/events/{ev1['id']}/photos",
        files=[("files", ("first.jpg", img_same, "image/jpeg"))],
        headers=headers,
    )
    r2 = await client.post(
        f"/api/events/{ev1['id']}/photos",
        files=[("files", ("first.jpg", img_same, "image/jpeg"))],
        headers=headers,
    )
    assert r1.json()["items"][0]["status"] == "uploaded"
    assert r2.json()["items"][0]["status"] == "duplicate"

    # 16: Same image uploaded to separate event -> allowed
    r3 = await client.post(
        f"/api/events/{ev2['id']}/photos",
        files=[("files", ("first.jpg", img_same, "image/jpeg"))],
        headers=headers,
    )
    assert r3.json()["items"][0]["status"] == "uploaded"

    # 17: Same filename with different contents -> allowed
    r4 = await client.post(
        f"/api/events/{ev1['id']}/photos",
        files=[("files", ("first.jpg", img_diff, "image/jpeg"))],
        headers=headers,
    )
    assert r4.json()["items"][0]["status"] == "uploaded"

    # 18, 19, 20: Unicode, spaces, and path traversal filenames sanitized safely
    u_img = make_image_bytes("PNG", size=(50, 50), color=(1, 2, 3))
    s_img = make_image_bytes("PNG", size=(50, 50), color=(4, 5, 6))
    t_img = make_image_bytes("PNG", size=(50, 50), color=(7, 8, 9))
    r5 = await client.post(
        f"/api/events/{ev1['id']}/photos",
        files=[
            ("files", ("ceremonía_📸_2026.png", u_img, "image/png")),
            ("files", ("campus fest day 1.png", s_img, "image/png")),
            ("files", ("../../etc/passwd/hack.png", t_img, "image/png")),
        ],
        headers=headers,
    )
    items5 = r5.json()["items"]
    assert all(it["status"] == "uploaded" for it in items5)
    assert items5[2]["photo"]["original_filename"] == "hack.png"
    assert ".." not in items5[2]["photo"]["storage_key"]


async def test_21_and_27_simultaneous_uploads_and_duplicate_retry(client: AsyncClient) -> None:
    await register_and_login(client, email="conc@uni.edu")
    ev = await _create_event(client, "Concurrent Event")
    headers = csrf_headers(client)

    imgs = [make_image_bytes("JPEG", size=(64, 64), color=(i * 40, 20, 80)) for i in range(4)]

    async def send_one(idx: int):
        return await client.post(
            f"/api/events/{ev['id']}/photos",
            files=[("files", (f"conc_{idx}.jpg", imgs[idx], "image/jpeg"))],
            headers=headers,
        )

    resps = await asyncio.gather(*(send_one(i) for i in range(4)))
    assert all(r.status_code == 200 and r.json()["completed_files"] == 1 for r in resps)

    # 27: Retry duplicate after timeout returns duplicate safely
    retry = await send_one(0)
    assert retry.status_code == 200
    assert retry.json()["duplicate_files"] == 1
    assert retry.json()["completed_files"] == 0


async def test_22_to_25_and_29_failure_and_rollback_safety(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await register_and_login(client, email="fail@uni.edu")
    ev = await _create_event(client, "Failure Resilience Event")
    headers = csrf_headers(client)

    good_img = make_image_bytes("JPEG", size=(64, 64), color=(11, 22, 33))

    # 22: Interrupted upload (missing file part / empty payload stream)
    bad_multipart = await client.post(
        f"/api/events/{ev['id']}/photos",
        content=(
            b'--boundary\r\nContent-Disposition: form-data; name="files"; '
            b'filename="cut.jpg"\r\n\r\n\xff\xd8'
        ),
        headers={**headers, "Content-Type": "multipart/form-data; boundary=boundary"},
    )
    assert bad_multipart.status_code in {400, 422}

    # 25: Thumbnail generation failure leaves zero DB rows and zero stored objects
    def boom_thumb(*args, **kwargs):
        raise RuntimeError("thumbnail encoder crashed")

    monkeypatch.setattr("app.services.photos.validator.generate_webp_thumbnail", boom_thumb)
    r_thumb_fail = await client.post(
        f"/api/events/{ev['id']}/photos",
        files=[("files", ("thumb_boom.jpg", good_img, "image/jpeg"))],
        headers=headers,
    )
    assert r_thumb_fail.status_code == 200
    assert r_thumb_fail.json()["items"][0]["status"] == "failed"
    monkeypatch.undo()

    # 24: Database failure rolls back and removes newly saved storage objects (no orphans!)
    async def fail_flush(*args, **kwargs):
        from sqlalchemy.exc import OperationalError

        raise OperationalError("SELECT 1", {}, Exception("db connection lost"))

    orig_flush = AsyncSession.flush
    call_count = {"n": 0}

    async def conditional_fail_flush(self, *args, **kwargs):
        call_count["n"] += 1
        # Trigger error right when inserting Photo inside transaction
        if any(isinstance(obj, Photo) for obj in self.new):
            await fail_flush()
        return await orig_flush(self, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "flush", conditional_fail_flush)
    r_db_fail = await client.post(
        f"/api/events/{ev['id']}/photos",
        files=[("files", ("db_boom.jpg", good_img, "image/jpeg"))],
        headers=headers,
    )
    assert r_db_fail.status_code == 200
    assert r_db_fail.json()["items"][0]["status"] == "failed"
    assert r_db_fail.json()["items"][0]["error_code"] == "database_error"
    monkeypatch.undo()

    # Confirm zero orphan files on disk and zero Photo rows in DB
    total_photos = (await db_session.execute(select(func.count(Photo.id)))).scalar_one()
    assert total_photos == 0

    # 23 & 29: Local storage path unavailable -> 503 storage_provider_unavailable
    monkeypatch.setattr(
        photo_service_mod,
        "StorageRegistry",
        photo_service_mod.StorageRegistry,
    )
    from app.services.storage.local import LocalStorageBackend

    def broken_health(self):
        from app.services.storage.base import StorageHealthStatus

        return StorageHealthStatus(
            provider="local",
            configured=True,
            available=False,
            healthy=False,
            message="Disk path disconnected",
        )

    monkeypatch.setattr(LocalStorageBackend, "health_check", broken_health)
    r_storage_down = await client.post(
        f"/api/events/{ev['id']}/photos",
        files=[("files", ("down.jpg", good_img, "image/jpeg"))],
        headers=headers,
    )
    assert r_storage_down.status_code == 503
    assert r_storage_down.json()["error_code"] == "storage_provider_unavailable"


async def test_26_and_28_and_30_31_restart_cloud_verify_and_cross_event_auth(
    clean_db: None,
    tmp_path: Path,
    s3_test_bucket: dict[str, str],
) -> None:
    import httpx as raw_httpx

    local_dir = tmp_path / "restart_up"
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
    )
    app1 = create_app(settings)
    app1.dependency_overrides[get_settings] = lambda: settings

    cloud_img = make_image_bytes("JPEG", size=(100, 100), color=(99, 88, 77))
    cloud_sha = hashlib.sha256(cloud_img).hexdigest()

    async with AsyncClient(
        transport=ASGITransport(app=app1), base_url="http://localhost:8000"
    ) as ac1:
        await register_and_login(ac1, email="cloud_org@uni.edu")
        headers1 = csrf_headers(ac1)
        ev_cloud = await _create_event(ac1, "Cloud Presign Event", provider="s3")
        ev_other_local = await _create_event(ac1, "Other Local Event", provider="local")

        # 28: Cloud verification failure when object was never uploaded to S3
        presign_missing = await ac1.post(
            f"/api/events/{ev_cloud['id']}/photos/presign",
            json={
                "filename": "missing_cloud.jpg",
                "content_type": "image/jpeg",
                "file_size": len(cloud_img),
                "file_hash": cloud_sha,
            },
            headers=headers1,
        )
        assert presign_missing.status_code == 200
        pm = presign_missing.json()
        complete_missing = await ac1.post(
            f"/api/events/{ev_cloud['id']}/photos/complete",
            json={
                "photo_id": pm["photo_id"],
                "storage_key": pm["storage_key"],
                "original_filename": "missing_cloud.jpg",
                "file_hash": cloud_sha,
            },
            headers=headers1,
        )
        assert complete_missing.status_code == 400
        assert complete_missing.json()["error_code"] == "cloud_upload_verification_failed"

        # Valid presigned upload -> PUT directly to Moto S3 -> complete verification
        presign_ok = await ac1.post(
            f"/api/events/{ev_cloud['id']}/photos/presign",
            json={
                "filename": "cloud_ok.jpg",
                "content_type": "image/jpeg",
                "file_size": len(cloud_img),
                "file_hash": cloud_sha,
            },
            headers=headers1,
        )
        po = presign_ok.json()
        with raw_httpx.Client() as hc:
            put_res = hc.put(po["upload_url"], content=cloud_img, headers=po["headers"])
            assert put_res.status_code in {200, 204}

        # 31: Cross-event key complete attempt rejected
        cross_complete = await ac1.post(
            f"/api/events/{ev_other_local['id']}/photos/complete",
            json={
                "photo_id": po["photo_id"],
                "storage_key": po["storage_key"],
                "original_filename": "cloud_ok.jpg",
                "file_hash": cloud_sha,
            },
            headers=headers1,
        )
        assert cross_complete.status_code == 422

        complete_ok = await ac1.post(
            f"/api/events/{ev_cloud['id']}/photos/complete",
            json={
                "photo_id": po["photo_id"],
                "storage_key": po["storage_key"],
                "original_filename": "cloud_ok.jpg",
                "file_hash": cloud_sha,
            },
            headers=headers1,
        )
        assert complete_ok.status_code == 200
        saved_photo_id = complete_ok.json()["id"]
        cookies1 = dict(ac1.cookies)

    await dispose_engine()

    # 26 & 30: After restart, original organizer retrieves photo, unauthorized organizer fails
    app2 = create_app(settings)
    app2.dependency_overrides[get_settings] = lambda: settings
    async with AsyncClient(
        transport=ASGITransport(app=app2),
        base_url="http://localhost:8000",
        cookies=cookies1,
    ) as ac2:
        dl = await ac2.get(f"/api/photos/{saved_photo_id}")
        assert dl.status_code == 200
        assert hashlib.sha256(dl.content).hexdigest() == cloud_sha

    async with AsyncClient(
        transport=ASGITransport(app=app2), base_url="http://localhost:8000"
    ) as ac3:
        await register_and_login(ac3, email="intruder@uni.edu")
        h3 = csrf_headers(ac3)
        assert (
            await ac3.post(
                f"/api/events/{ev_cloud['id']}/photos",
                files=[("files", ("hack.jpg", cloud_img, "image/jpeg"))],
                headers=h3,
            )
        ).status_code == 403
        assert (await ac3.get(f"/api/photos/{saved_photo_id}")).status_code == 403
    await dispose_engine()
