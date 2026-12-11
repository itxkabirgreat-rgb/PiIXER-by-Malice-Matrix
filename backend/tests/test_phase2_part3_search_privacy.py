"""Phase 2 Part 3 Gate Tests: Consent, Event-Scoped Selfie Search, Errors & Privacy."""

from __future__ import annotations

import hashlib
import io
import logging
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from redis import Redis
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import dispose_engine, get_sync_session_factory
from app.main import create_app
from app.models.event import EventAccessToken
from app.models.face import Face
from app.models.photo import Photo
from app.models.search import SearchSession, SearchSessionMatch
from app.repositories.faces import FaceRecordInput, persist_photo_faces_sync
from app.services.search.rate_limit import reset_in_memory_rate_limits
from app.services.search.service import (
    _selfie_temp_root,
    cleanup_stale_temp_selfies_and_expired_sessions,
)
from app.services.storage.factory import StorageRegistry
from app.services.storage.keys import build_original_key, build_thumbnail_key
from app.services.vision import (
    BoundingBox,
    DetectedFace,
    FaceEmbeddingResult,
    FaceLandmarks,
    FaceQualityResult,
    ModelUnavailableError,
    VisionModelManager,
    get_model_spec,
)
from tests.conftest import TEST_DATABASE_URL, csrf_headers, register_and_login


def _unit_vec(dim: int, hot: int, second: tuple[int, float] | None = None) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float32)
    vec[hot] = 1.0
    if second is not None:
        vec[second[0]] = second[1]
    return (vec / np.linalg.norm(vec)).astype(np.float32)


def _textured_image_bytes(
    width: int = 240,
    height: int = 240,
    *,
    fmt: str = "JPEG",
    exif_orientation: int | None = None,
    seed: int = 11,
) -> bytes:
    rng = np.random.default_rng(seed)
    arr = rng.integers(30, 220, size=(height, width, 3), dtype=np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    if exif_orientation is not None:
        exif = img.getexif()
        exif[274] = exif_orientation
        img.save(buf, format=fmt, exif=exif.tobytes())
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


def _face_row(x: float, y: float, w: float, h: float, score: float = 0.94) -> list[float]:
    return [
        x,
        y,
        w,
        h,
        x + 0.3 * w,
        y + 0.35 * h,
        x + 0.7 * w,
        y + 0.35 * h,
        x + 0.5 * w,
        y + 0.55 * h,
        x + 0.35 * w,
        y + 0.78 * h,
        x + 0.65 * w,
        y + 0.78 * h,
        score,
    ]


def _make_detected(event_id: uuid.UUID, photo_id: uuid.UUID, x: float = 40.0) -> DetectedFace:
    row = np.array(_face_row(x, 40.0, 90.0, 110.0, 0.95), dtype=np.float32)
    return DetectedFace(
        face_id=uuid.uuid4(),
        event_id=event_id,
        photo_id=photo_id,
        bbox=BoundingBox(x=x, y=40.0, width=90.0, height=110.0),
        landmarks=FaceLandmarks(
            right_eye=(float(row[4]), float(row[5])),
            left_eye=(float(row[6]), float(row[7])),
            nose_tip=(float(row[8]), float(row[9])),
            right_mouth=(float(row[10]), float(row[11])),
            left_mouth=(float(row[12]), float(row[13])),
        ),
        score=0.95,
        raw_processed_row=row,
        quality=FaceQualityResult(
            passed=True,
            face_width=90.0,
            face_height=110.0,
            min_dimension=90.0,
            in_bounds_ratio=1.0,
            eye_distance_px=36.0,
            landmarks_valid=True,
            blur_score=110.0,
            brightness_mean=128.0,
            contrast_std=45.0,
            rejection_reasons=[],
        ),
        detection_model="yunet_2026may",
        detection_model_version="2026may",
        detected_at=datetime.now(UTC),
    )


def _make_emb(vec: np.ndarray, *, checksum: str = "a" * 64) -> FaceEmbeddingResult:
    return FaceEmbeddingResult(
        vector=vec.astype(np.float32),
        dimension=128,
        dtype="float32",
        l2_norm=float(np.linalg.norm(vec)),
        model_family="sface",
        model_version="2021dec",
        model_checksum=checksum,
        preprocessing_version="v1_bgr_exif_l2",
        normalization="l2",
    )


class _StubDet:
    def __init__(self, rows: np.ndarray | None, *, raise_exc: Exception | None = None) -> None:
        self.rows = rows
        self.raise_exc = raise_exc

    def setInputSize(self, _sz: tuple[int, int]) -> None:  # noqa: N802
        return

    def detect(self, _img: np.ndarray) -> tuple[int, np.ndarray | None]:
        if self.raise_exc is not None:
            raise self.raise_exc
        return 1, self.rows


class _StubRec:
    def __init__(self, vec: np.ndarray) -> None:
        self.vec = vec

    def alignCrop(self, _img: np.ndarray, _row: np.ndarray) -> np.ndarray:  # noqa: N802
        return np.full((112, 112, 3), 120, dtype=np.uint8)

    def feature(self, _crop: np.ndarray) -> np.ndarray:
        return self.vec.reshape(1, 128)


def _build_stub_vision_manager(
    tmp_path: Path,
    *,
    det_rows: np.ndarray | None,
    query_vec: np.ndarray,
    checksum_override: str = "a" * 64,
    det_raise: Exception | None = None,
) -> VisionModelManager:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / get_model_spec("yunet_2026may").filename).write_bytes(b"det")
    (tmp_path / get_model_spec("sface_2021dec").filename).write_bytes(b"rec")
    cfg = Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        vision_models_dir=str(tmp_path),
        vision_require_model_checksum=False,
    )
    mgr = VisionModelManager(cfg)
    det = _StubDet(det_rows, raise_exc=det_raise)
    rec = _StubRec(query_vec)

    def _custom_create(**_kw):
        return det, rec, 128

    mgr._create_and_probe = _custom_create  # type: ignore[method-assign]
    bundle = mgr.ensure_loaded(require_checksum=False)
    bundle.recognizer_sha256 = checksum_override
    return mgr


def _clear_rate_limit_keys(redis_url: str) -> None:
    reset_in_memory_rate_limits()
    r = Redis.from_url(redis_url, socket_connect_timeout=1)
    try:
        keys = list(r.scan_iter(match="grabpic:rl:*"))
        if keys:
            r.delete(*keys)
    finally:
        r.close()


async def _setup_event_with_photo_and_face(
    ac: AsyncClient,
    registry: StorageRegistry,
    *,
    name: str,
    vectors: list[tuple[np.ndarray, float]] | None = None,
    provider: str = "local",
    checksum: str = "a" * 64,
    processing_status: str = "COMPLETED",
) -> tuple[dict, str, list[uuid.UUID]]:
    ev = (
        await ac.post(
            "/api/events",
            json={
                "name": name,
                "event_date": "2026-12-25T10:00:00Z",
                "storage_provider": provider,
            },
            headers=csrf_headers(ac),
        )
    ).json()
    qr = (await ac.get(f"/api/events/{ev['id']}/qr")).json()
    raw_token = qr["public_url"].rsplit("/e/", 1)[1]

    photo_ids: list[uuid.UUID] = []
    if vectors:
        img_bytes = _textured_image_bytes(seed=len(name) + len(vectors))
        backend = registry.get_backend(provider)
        session_factory = get_sync_session_factory()
        with session_factory() as sync_db:
            event_id = uuid.UUID(ev["id"])
            for idx, (vec, _x_offset) in enumerate(vectors):
                # Separate photo unless two faces belong to the same photo via tuple
                pid = uuid.uuid4()
                orig_key = build_original_key(event_id, pid, "jpg")
                thumb_key = build_thumbnail_key(event_id, pid)
                backend.save(orig_key, img_bytes, content_type="image/jpeg")
                backend.save(thumb_key, b"RIFFWEBPTHUMB", content_type="image/webp")
                photo = Photo(
                    id=pid,
                    event_id=event_id,
                    storage_provider=provider,
                    storage_key=orig_key,
                    thumbnail_storage_key=thumb_key,
                    original_filename=f"photo_{idx}.jpg",
                    file_hash=hashlib.sha256(f"{event_id}:{idx}".encode()).hexdigest(),
                    mime_type="image/jpeg",
                    file_size=len(img_bytes),
                    width=240,
                    height=240,
                    upload_status="verified",
                    processing_status=processing_status,
                    faces_count=1,
                )
                sync_db.add(photo)
                sync_db.flush()
                persist_photo_faces_sync(
                    sync_db,
                    photo=photo,
                    face_inputs=[
                        FaceRecordInput(
                            detected=_make_detected(event_id, pid, x=30.0 + idx * 10),
                            embedding=_make_emb(vec, checksum=checksum),
                        )
                    ],
                )
                photo_ids.append(pid)
            sync_db.commit()

    return ev, raw_token, photo_ids


# ---------------------------------------------------------------------------
# 1. End-to-End Selfie Search, Grouping, Pagination, Thresholds & Isolation
# ---------------------------------------------------------------------------


async def test_consent_selfie_search_ranking_dedup_pagination_and_s3_local_urls(
    clean_db: None,
    tmp_path: Path,
    s3_test_bucket: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir = tmp_path / "search_storage"
    storage_dir.mkdir()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(storage_dir),
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        s3_endpoint_url=s3_test_bucket["endpoint_url"],
        s3_access_key_id=s3_test_bucket["access_key_id"],
        s3_secret_access_key=s3_test_bucket["secret_access_key"],
        s3_bucket_name=s3_test_bucket["bucket_name"],
        s3_region=s3_test_bucket["region"],
        search_similarity_threshold=0.45,
        search_min_similarity_threshold=0.35,
        search_rate_limit_requests=100,
        celery_auto_enqueue_on_upload=False,
    )
    _clear_rate_limit_keys(settings.redis_url)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    registry = StorageRegistry(settings)

    q_vec = _unit_vec(128, 0)
    near_vec = _unit_vec(128, 0, second=(1, 0.4))  # cos = 1/sqrt(1.16) ~= 0.928
    borderline_below = _unit_vec(128, 0, second=(2, 2.5))  # cos ~= 0.371 (< 0.45)
    non_match = _unit_vec(128, 9)

    stub_mgr = _build_stub_vision_manager(
        tmp_path / "models_main",
        det_rows=np.array([_face_row(40, 40, 90, 110, 0.96)], dtype=np.float32),
        query_vec=q_vec,
    )
    monkeypatch.setattr(
        "app.services.search.service.get_vision_model_manager",
        lambda *_a: stub_mgr,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://localhost:8000",
    ) as ac:
        await register_and_login(ac, email="search_org@uni.edu")
        ev_a, tok_a, pids_a = await _setup_event_with_photo_and_face(
            ac,
            registry,
            name="Local Event A",
            vectors=[(near_vec, 10), (borderline_below, 20), (non_match, 30)],
            provider="local",
        )
        # Add a multi-face photo inside Event A containing TWO matching faces for query_vec
        multi_pid = uuid.uuid4()
        session_factory = get_sync_session_factory()
        with session_factory() as sync_db:
            backend = registry.get_backend("local")
            img_b = _textured_image_bytes(seed=99)
            orig_k = build_original_key(uuid.UUID(ev_a["id"]), multi_pid, "jpg")
            thumb_k = build_thumbnail_key(uuid.UUID(ev_a["id"]), multi_pid)
            backend.save(orig_k, img_b, content_type="image/jpeg")
            backend.save(thumb_k, b"MULTI_THUMB_WEBP", content_type="image/webp")
            multi_photo = Photo(
                id=multi_pid,
                event_id=uuid.UUID(ev_a["id"]),
                storage_provider="local",
                storage_key=orig_k,
                thumbnail_storage_key=thumb_k,
                original_filename="twin_match.jpg",
                file_hash="m" * 64,
                mime_type="image/jpeg",
                file_size=len(img_b),
                width=240,
                height=240,
                upload_status="verified",
                processing_status="COMPLETED",
                faces_count=2,
            )
            sync_db.add(multi_photo)
            sync_db.flush()
            persist_photo_faces_sync(
                sync_db,
                photo=multi_photo,
                face_inputs=[
                    FaceRecordInput(
                        detected=_make_detected(uuid.UUID(ev_a["id"]), multi_pid, x=20.0),
                        embedding=_make_emb(q_vec),
                    ),
                    FaceRecordInput(
                        detected=_make_detected(uuid.UUID(ev_a["id"]), multi_pid, x=130.0),
                        embedding=_make_emb(near_vec),
                    ),
                ],
            )
            sync_db.commit()

        # Event B in S3 storage has an exact match (1.0), MUST remain invisible to Event A
        ev_b, tok_b, pids_b = await _setup_event_with_photo_and_face(
            ac,
            registry,
            name="Cloud S3 Event B",
            vectors=[(q_vec, 10)],
            provider="s3",
        )
        ac.cookies.clear()

        # 1. Public QR resolution includes consent explanation notice
        info_res = await ac.get(f"/api/public/events/{tok_a}")
        assert info_res.status_code == 200
        info = info_res.json()
        assert info["public_slug"] == ev_a["public_slug"]
        assert info["phase2_ready"] is True
        assert info["consent_notice"]["consent_version"] == settings.search_consent_version

        # 2. Explicit consent issues hashed SearchSession + token
        consent_res = await ac.post(
            f"/api/public/events/{ev_a['public_slug']}/consent",
            json={"accepted": True, "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_a},
        )
        assert consent_res.status_code == 200
        c_data = consent_res.json()
        search_id = c_data["search_id"]
        search_token = c_data["search_token"]
        assert c_data["consent_accepted"] is True

        # 3. Search Event A with EXIF-rotated JPEG selfie; verify ranking & deduplication
        exif_selfie = _textured_image_bytes(160, 120, exif_orientation=6)
        search_res = await ac.post(
            f"/api/public/events/{ev_a['public_slug']}/search?limit=1&offset=0",
            files=[("file", ("selfie.jpg", exif_selfie, "image/jpeg"))],
            headers={"X-Event-Token": tok_a, "X-Search-Token": search_token},
        )
        assert search_res.status_code == 200
        sr = search_res.json()
        assert sr["status"] == "completed"
        assert sr["score_type"] == "cosine_similarity"
        assert "not a probability" in sr["score_disclaimer"]
        # multi_pid + pids_a[0]; borderline_below & non_match & ev_b excluded
        assert sr["total_matches"] == 2
        assert sr["has_more"] is True
        assert sr["results"][0]["photo_id"] == str(multi_pid)
        assert sr["results"][0]["matched_face_count"] == 2
        assert sr["results"][0]["match_score"] == pytest.approx(1.0, abs=1e-4)

        # Page 2 via GET /api/public/search/{search_id}/results
        page2 = await ac.get(
            f"/api/public/search/{search_id}/results?limit=1&offset=1",
            headers={"X-Search-Token": search_token},
        )
        assert page2.status_code == 200
        p2_data = page2.json()
        assert len(p2_data["results"]) == 1
        assert p2_data["results"][0]["photo_id"] == str(pids_a[0])
        assert p2_data["has_more"] is False
        # Event B photo MUST NEVER appear
        all_matched_ids = {item["photo_id"] for item in sr["results"] + p2_data["results"]}
        assert str(pids_b[0]) not in all_matched_ids

        # Authorized signed thumbnail retrieval succeeds for matched photo
        thumb_url = sr["results"][0]["thumbnail_url"]
        thumb_resp = await ac.get(thumb_url)
        assert thumb_resp.status_code == 200
        assert thumb_resp.content == b"MULTI_THUMB_WEBP"

        # Status endpoint confirms temp cleanup and never exposes raw embeddings
        st_resp = await ac.get(
            f"/api/public/search/{search_id}/status",
            headers={"X-Search-Token": search_token},
        )
        assert st_resp.status_code == 200
        assert st_resp.json()["temp_cleaned"] is True
        assert "embedding" not in st_resp.text

        # Search Cloud S3 Event B with inline consent and retrieve S3 thumbnail via signed URL
        s3_search = await ac.post(
            f"/api/public/events/{ev_b['public_slug']}/search",
            files=[("file", ("selfie.jpg", exif_selfie, "image/jpeg"))],
            data={
                "consent_accepted": "true",
                "consent_version": settings.search_consent_version,
            },
            headers={"X-Event-Token": tok_b},
        )
        assert s3_search.status_code == 200
        s3_data = s3_search.json()
        assert s3_data["total_matches"] == 1
        assert s3_data["results"][0]["photo_id"] == str(pids_b[0])
        assert (await ac.get(s3_data["results"][0]["thumbnail_url"])).status_code == 200

        # Non-matching query vector yields explicit no-match response (never leaks photos)
        stub_nonmatch = _build_stub_vision_manager(
            tmp_path / "models_nomatch",
            det_rows=np.array([_face_row(40, 40, 90, 110, 0.96)], dtype=np.float32),
            query_vec=_unit_vec(128, 77),
        )
        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager",
            lambda *_a: stub_nonmatch,
        )
        nomatch_res = await ac.post(
            f"/api/public/events/{ev_a['public_slug']}/search",
            files=[("file", ("selfie.jpg", exif_selfie, "image/jpeg"))],
            data={
                "consent_accepted": "true",
                "consent_version": settings.search_consent_version,
            },
            headers={"X-Event-Token": tok_a},
        )
        assert nomatch_res.status_code == 200
        assert nomatch_res.json()["total_matches"] == 0
        assert nomatch_res.json()["results"] == []

    await dispose_engine()


# ---------------------------------------------------------------------------
# 2. Explicit Error Handling, Indexing States & Edge Cases
# ---------------------------------------------------------------------------


async def test_search_error_mapping_selfie_validation_indexing_and_model_mismatch(
    clean_db: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir = tmp_path / "err_storage"
    storage_dir.mkdir()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(storage_dir),
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        search_selfie_max_file_bytes=60_000,
        search_rate_limit_requests=100,
        celery_auto_enqueue_on_upload=False,
    )
    _clear_rate_limit_keys(settings.redis_url)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    registry = StorageRegistry(settings)
    q_vec = _unit_vec(128, 0)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://localhost:8000",
    ) as ac:
        await register_and_login(ac, email="err_org@uni.edu")
        ev_empty, tok_empty, _ = await _setup_event_with_photo_and_face(
            ac, registry, name="Empty Event", vectors=None
        )
        ev_partial, tok_partial, _ = await _setup_event_with_photo_and_face(
            ac,
            registry,
            name="Partial Indexing Event",
            vectors=[(q_vec, 10)],
            processing_status="QUEUED",
        )
        ev_mismatch, tok_mismatch, _ = await _setup_event_with_photo_and_face(
            ac,
            registry,
            name="Old Model Event",
            vectors=[(q_vec, 10)],
            checksum="9" * 64,
        )
        headers_org = csrf_headers(ac)
        valid_selfie = _textured_image_bytes(160, 160)

        # Single-face stub manager
        mgr_one = _build_stub_vision_manager(
            tmp_path / "m_one",
            det_rows=np.array([_face_row(30, 30, 80, 100, 0.96)], dtype=np.float32),
            query_vec=q_vec,
        )
        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager",
            lambda *_a: mgr_one,
        )

        # Missing/unknown event & cross-event session isolation
        missing_ev = await ac.post(
            "/api/public/events/does-not-exist-slug/consent",
            json={"accepted": True, "consent_version": settings.search_consent_version},
        )
        assert missing_ev.status_code == 404
        assert missing_ev.json()["error_code"] == "event_not_found"

        consent_a = (
            await ac.post(
                f"/api/public/events/{ev_empty['public_slug']}/consent",
                json={"accepted": True, "consent_version": settings.search_consent_version},
                headers={"X-Event-Token": tok_empty},
            )
        ).json()
        cross_session_resp = await ac.post(
            f"/api/public/events/{ev_partial['public_slug']}/search",
            files=[("file", ("s.jpg", valid_selfie, "image/jpeg"))],
            headers={"X-Event-Token": tok_partial, "X-Search-Token": consent_a["search_token"]},
        )
        assert cross_session_resp.status_code == 403
        assert cross_session_resp.json()["error_code"] == "cross_event_session_forbidden"

        # Missing & rejected consent blocked
        no_consent = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("s.jpg", valid_selfie, "image/jpeg"))],
            headers={"X-Event-Token": tok_empty},
        )
        assert no_consent.status_code == 403
        assert no_consent.json()["error_code"] == "consent_required"

        rej_consent = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/consent",
            json={"accepted": False, "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert rej_consent.status_code == 403
        assert rej_consent.json()["error_code"] == "consent_rejected"

        # Empty event search returns empty index_status clean
        empty_search = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("s.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert empty_search.status_code == 200
        assert empty_search.json()["index_status"] == "empty"
        assert empty_search.json()["results"] == []

        # Search during active indexing returns index_status="indexing_in_progress"
        idx_search = await ac.post(
            f"/api/public/events/{ev_partial['public_slug']}/search",
            files=[("file", ("s.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_partial},
        )
        assert idx_search.status_code == 200
        assert idx_search.json()["index_status"] == "indexing_in_progress"

        # Partial index status + storage retrieval failure mapping
        with get_sync_session_factory()() as sync_db:
            sync_db.execute(
                update(Photo)
                .where(Photo.event_id == uuid.UUID(ev_partial["id"]))
                .values(processing_status="PARTIALLY_COMPLETED")
            )
            sync_db.commit()
        part_search = await ac.post(
            f"/api/public/events/{ev_partial['public_slug']}/search",
            files=[("file", ("s.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_partial},
        )
        assert part_search.status_code == 200
        assert part_search.json()["index_status"] == "partial"
        part_thumb_url = part_search.json()["results"][0]["thumbnail_url"]
        part_photo_row = (
            get_sync_session_factory()().execute(
                select(Photo).where(Photo.event_id == uuid.UUID(ev_partial["id"]))
            )
        ).scalar_one()
        registry.get_backend("local").delete(part_photo_row.thumbnail_storage_key or "")
        missing_thumb_resp = await ac.get(part_thumb_url)
        assert missing_thumb_resp.status_code == 503
        assert missing_thumb_resp.json()["error_code"] == "storage_retrieval_failed"

        # Model mismatch rejected with 409 incompatible_embedding_model
        mismatch_resp = await ac.post(
            f"/api/public/events/{ev_mismatch['public_slug']}/search",
            files=[("file", ("s.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_mismatch},
        )
        assert mismatch_resp.status_code == 409
        assert mismatch_resp.json()["error_code"] == "incompatible_embedding_model"

        # Invalid, empty, and oversized selfie payloads
        empty_payload = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("empty.jpg", b"", "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert empty_payload.status_code == 422
        assert empty_payload.json()["error_code"] == "empty_image"

        corrupt_payload = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("bad.jpg", b"not-an-image", "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert corrupt_payload.status_code == 422
        assert corrupt_payload.json()["error_code"] == "image_decode_failed"

        oversized_payload = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("huge.jpg", b"A" * 65_000, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert oversized_payload.status_code == 413
        assert oversized_payload.json()["error_code"] == "image_too_large"

        # Zero faces detected
        mgr_zero = _build_stub_vision_manager(
            tmp_path / "m_zero", det_rows=None, query_vec=q_vec
        )
        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager", lambda *_a: mgr_zero
        )
        zero_resp = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("zero.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert zero_resp.status_code == 422
        assert zero_resp.json()["error_code"] == "selfie_no_face_detected"

        # Multiple faces detected -> asks for single-person selfie
        mgr_two = _build_stub_vision_manager(
            tmp_path / "m_two",
            det_rows=np.array(
                [_face_row(10, 20, 60, 80, 0.95), _face_row(100, 20, 60, 80, 0.92)],
                dtype=np.float32,
            ),
            query_vec=q_vec,
        )
        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager", lambda *_a: mgr_two
        )
        two_resp = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("two.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert two_resp.status_code == 422
        assert two_resp.json()["error_code"] == "multiple_selfie_faces"

        # Face too small
        mgr_small = _build_stub_vision_manager(
            tmp_path / "m_small",
            det_rows=np.array([_face_row(40, 40, 12, 14, 0.9)], dtype=np.float32),
            query_vec=q_vec,
        )
        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager", lambda *_a: mgr_small
        )
        small_resp = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("small.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert small_resp.status_code == 422
        assert small_resp.json()["error_code"] == "selfie_face_too_small"

        # Model unavailable & vector search DB error never leak tracebacks
        class _DegradedMgr:
            def ensure_loaded(self):
                raise ModelUnavailableError("Weights offline")

        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager", lambda *_a: _DegradedMgr()
        )
        mod_down = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/search",
            files=[("file", ("ok.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert mod_down.status_code == 503
        assert "Traceback" not in mod_down.text

        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager", lambda *_a: mgr_one
        )

        async def _boom_vec(*_a, **_kw):
            raise OperationalError("pgvector err", {}, Exception("db down"))

        monkeypatch.setattr(
            "app.services.search.service.search_event_faces_exact_async", _boom_vec
        )
        vec_err = await ac.post(
            f"/api/public/events/{ev_partial['public_slug']}/search",
            files=[("file", ("ok.jpg", valid_selfie, "image/jpeg"))],
            data={"consent_accepted": "true", "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_partial},
        )
        assert vec_err.status_code == 503
        assert vec_err.json()["error_code"] == "vector_search_failed"

        # Expired event QR token, revoked token, and inactive event checks
        session_factory = get_sync_session_factory()
        with session_factory() as sync_db:
            tok_row = (
                sync_db.execute(
                    select(EventAccessToken).where(
                        EventAccessToken.event_id == uuid.UUID(ev_empty["id"])
                    )
                )
            ).scalar_one()
            tok_row.expires_at = datetime.now(UTC) - timedelta(minutes=5)
            sync_db.commit()

        exp_tok_res = await ac.post(
            f"/api/public/events/{ev_empty['public_slug']}/consent",
            json={"accepted": True, "consent_version": settings.search_consent_version},
            headers={"X-Event-Token": tok_empty},
        )
        assert exp_tok_res.status_code == 403
        assert exp_tok_res.json()["error_code"] == "event_token_expired"

        # Rotate QR token -> old token fails revoked; deactivate event -> new token fails inactive
        regen_partial = (
            await ac.post(
                f"/api/events/{ev_partial['id']}/qr/regenerate",
                json={"rotate_token": True},
                headers=headers_org,
            )
        ).json()
        new_tok_partial = regen_partial["public_url"].rsplit("/e/", 1)[1]
        assert (
            await ac.post(
                f"/api/public/events/{ev_partial['public_slug']}/consent",
                json={"accepted": True, "consent_version": settings.search_consent_version},
                headers={"X-Event-Token": tok_partial},
            )
        ).json()["error_code"] == "event_token_revoked"

        await ac.patch(
            f"/api/events/{ev_partial['id']}",
            json={"status": "inactive"},
            headers=headers_org,
        )
        assert (
            await ac.post(
                f"/api/public/events/{ev_partial['public_slug']}/consent",
                json={"accepted": True, "consent_version": settings.search_consent_version},
                headers={"X-Event-Token": new_tok_partial},
            )
        ).json()["error_code"] == "event_inactive"

    await dispose_engine()


# ---------------------------------------------------------------------------
# 3. Privacy, Temp Cleanup, Crash Recovery, Anti-Enumeration, Logs & Deletion
# ---------------------------------------------------------------------------


async def test_privacy_cleanup_crash_recovery_anti_enumeration_logs_rate_limit_and_delete(
    clean_db: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    db_session: AsyncSession,
) -> None:
    storage_dir = tmp_path / "priv_storage"
    storage_dir.mkdir()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(storage_dir),
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        search_similarity_threshold=0.45,
        search_rate_limit_requests=4,
        search_rate_limit_window_seconds=60,
        search_media_url_ttl_seconds=15,
        search_temp_stale_seconds=60,
        celery_auto_enqueue_on_upload=False,
    )
    _clear_rate_limit_keys(settings.redis_url)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    registry = StorageRegistry(settings)
    q_vec = _unit_vec(128, 4)

    mgr = _build_stub_vision_manager(
        tmp_path / "priv_models",
        det_rows=np.array([_face_row(40, 40, 90, 110, 0.96)], dtype=np.float32),
        query_vec=q_vec,
    )
    monkeypatch.setattr("app.services.search.service.get_vision_model_manager", lambda *_a: mgr)

    caplog.set_level(logging.INFO)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://localhost:8000",
    ) as ac:
        await register_and_login(ac, email="priv_org@uni.edu")
        headers_org = csrf_headers(ac)
        ev, tok, pids = await _setup_event_with_photo_and_face(
            ac,
            registry,
            name="Privacy Event",
            vectors=[(q_vec, 10), (_unit_vec(128, 9), 20)],
        )
        matched_pid, unmatched_pid = pids[0], pids[1]

        photos_before = int(
            (await db_session.execute(select(func.count(Photo.id)))).scalar_one()
        )
        faces_before = int((await db_session.execute(select(func.count(Face.id)))).scalar_one())

        # Record consent & search cleanly
        ac_cookies_saved = dict(ac.cookies)
        ac.cookies.clear()
        consent = (
            await ac.post(
                f"/api/public/events/{ev['public_slug']}/consent",
                json={"accepted": True, "consent_version": settings.search_consent_version},
                headers={"X-Event-Token": tok},
            )
        ).json()
        s_id = consent["search_id"]
        s_tok = consent["search_token"]
        assert consent["event_slug"] == ev["public_slug"]

        selfie_payload = _textured_image_bytes(160, 160, seed=55)
        sr = (
            await ac.post(
                f"/api/public/events/{ev['public_slug']}/search",
                files=[("file", ("private_selfie.jpg", selfie_payload, "image/jpeg"))],
                headers={"X-Event-Token": tok, "X-Search-Token": s_tok},
            )
        ).json()

        # 1. Selfie never inserted into DB photos, permanent faces index, or temp remnants
        photos_after = int(
            (await db_session.execute(select(func.count(Photo.id)))).scalar_one()
        )
        faces_after = int(
            (await db_session.execute(select(func.count(Face.id)))).scalar_one()
        )
        assert photos_after == photos_before
        assert faces_after == faces_before
        leftover_dirs = [
            d for d in _selfie_temp_root().iterdir() if d.name.startswith("grabpic_selfie_")
        ]
        assert leftover_dirs == []

        # 2. Signed URL cannot enumerate unmatched photo_id or tamper signature or expire
        valid_thumb_url = sr["results"][0]["thumbnail_url"]
        assert f"/{matched_pid}" in valid_thumb_url
        assert (await ac.get(valid_thumb_url)).status_code == 200
        assert (
            await ac.get(valid_thumb_url.replace(str(matched_pid), str(unmatched_pid)))
        ).status_code == 403
        assert (
            await ac.get(valid_thumb_url[:-4] + "0000")
        ).status_code == 403

        # Simulate expired timestamp cleanly via custom Settings/time check
        from app.services.search.service import sign_search_media_url

        expired_url = sign_search_media_url(
            search_id=uuid.UUID(s_id),
            photo_id=matched_pid,
            variant="thumbnail",
            expires_at=datetime.now(UTC) - timedelta(seconds=10),
            settings=settings,
        )
        exp_resp = await ac.get(expired_url)
        assert exp_resp.status_code == 403
        assert exp_resp.json()["error_code"] == "signed_url_expired"

        # 3. Threshold floor blocks low-threshold gallery enumeration attack
        enum_attempt = await ac.post(
            f"/api/public/events/{ev['public_slug']}/search",
            files=[("file", ("s.jpg", selfie_payload, "image/jpeg"))],
            data={
                "consent_accepted": "true",
                "consent_version": settings.search_consent_version,
                "threshold": "-1.0",
            },
            headers={"X-Event-Token": tok},
        )
        assert enum_attempt.status_code == 422

        # 4. Expired SearchSession cannot be reused or queried
        _clear_rate_limit_keys(settings.redis_url)
        session_factory = get_sync_session_factory()
        with session_factory() as sync_db:
            past_created = datetime.now(UTC) - timedelta(seconds=600)
            past_expired = datetime.now(UTC) - timedelta(seconds=5)
            sync_db.execute(
                update(SearchSession)
                .where(SearchSession.id == uuid.UUID(s_id))
                .values(created_at=past_created, expires_at=past_expired)
            )
            sync_db.commit()
        assert (
            await ac.get(
                f"/api/public/search/{s_id}/results",
                headers={"X-Search-Token": s_tok},
            )
        ).status_code == 403
        assert (await ac.get(valid_thumb_url)).status_code == 403

        # 5. Exception cleanup check + orphaned crash temp recovery
        failing_mgr = _build_stub_vision_manager(
            tmp_path / "fail_models",
            det_rows=None,
            query_vec=q_vec,
            det_raise=RuntimeError("simulated mid-search crash"),
        )
        monkeypatch.setattr(
            "app.services.search.service.get_vision_model_manager", lambda *_a: failing_mgr
        )
        c_fail = (
            await ac.post(
                f"/api/public/events/{ev['public_slug']}/consent",
                json={"accepted": True, "consent_version": settings.search_consent_version},
                headers={"X-Event-Token": tok},
            )
        ).json()
        crash_res = await ac.post(
            f"/api/public/events/{ev['public_slug']}/search",
            files=[("file", ("crash.jpg", selfie_payload, "image/jpeg"))],
            headers={"X-Event-Token": tok, "X-Search-Token": c_fail["search_token"]},
        )
        assert crash_res.status_code == 500
        leftover_after_crash = [
            d for d in _selfie_temp_root().iterdir() if d.name.startswith("grabpic_selfie_")
        ]
        assert leftover_after_crash == []
        st_failed = (
            await ac.get(
                f"/api/public/search/{c_fail['search_id']}/status",
                headers={"X-Search-Token": c_fail["search_token"]},
            )
        ).json()
        assert st_failed["status"] == "failed"
        assert st_failed["temp_cleaned"] is True

        # Create old stale dir manually to test crash-recovery sweeper + expired session purge
        stale_dir = _selfie_temp_root() / f"grabpic_selfie_crash_{uuid.uuid4().hex}"
        stale_dir.mkdir(parents=True, exist_ok=True)
        (stale_dir / "orphan.bin").write_bytes(b"stale")
        stale_mtime = time.time() - 3600
        os.utime(stale_dir, (stale_mtime, stale_mtime))
        cleanup_out = await cleanup_stale_temp_selfies_and_expired_sessions(
            db_session,
            settings=settings,
            purge_expired_after_seconds=0,
        )
        assert cleanup_out["stale_temp_dirs_removed"] >= 1
        assert not stale_dir.exists()
        assert (
            await db_session.execute(
                select(func.count(SearchSessionMatch.id)).where(
                    SearchSessionMatch.search_session_id == uuid.UUID(s_id)
                )
            )
        ).scalar_one() == 0

        # 6. Rate limiting triggers 429 cleanly after configured limit=4
        _clear_rate_limit_keys(settings.redis_url)
        statuses = []
        for _ in range(5):
            r_rl = await ac.post(
                f"/api/public/events/{ev['public_slug']}/consent",
                json={"accepted": True, "consent_version": settings.search_consent_version},
                headers={"X-Event-Token": tok},
            )
            statuses.append(r_rl.status_code)
        assert statuses[:4] == [200, 200, 200, 200]
        assert statuses[4] == 429

        # 7. Logs never contain secret tokens, embeddings, or raw selfie data
        joined_logs = "\n".join(
            f"{rec.getMessage()} {getattr(rec, 'extra_fields', '')}"
            for rec in caplog.records
        )
        assert s_tok not in joined_logs
        assert tok not in joined_logs

        # 8. Organizer DELETE event removes all faces/embeddings and search sessions cleanly
        ac.cookies.update(ac_cookies_saved)
        del_resp = await ac.delete(
            f"/api/events/{ev['id']}",
            headers=headers_org,
        )
        assert del_resp.status_code == 200
        assert (
            await db_session.execute(
                select(func.count(Face.id)).where(Face.event_id == uuid.UUID(ev["id"]))
            )
        ).scalar_one() == 0

    await dispose_engine()
