"""Phase 2 Part 2 Gate Tests: Embeddings, PostgreSQL+pgvector, Celery/Redis, Recovery & APIs."""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from httpx import AsyncClient
from PIL import Image
from redis import Redis
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.celery_app import celery_app
from app.core.config import Settings
from app.core.database import get_sync_session_factory
from app.models.event import Event
from app.models.face import Face
from app.models.job import ProcessingJob, build_job_idempotency_key
from app.models.photo import Photo
from app.models.user import User
from app.repositories.faces import (
    FaceRecordInput,
    check_event_embedding_compatibility_async,
    get_event_processing_progress_async,
    persist_photo_faces_sync,
    search_event_faces_exact_async,
    search_event_faces_exact_sync,
)
from app.services.auth.passwords import hash_password
from app.services.jobs.pipeline import (
    classify_processing_error,
    compute_retry_delay_seconds,
    enqueue_photo_processing,
    ensure_processing_job_for_photo_sync,
    process_photo_job_sync,
    recover_stuck_and_pending_jobs_sync,
)
from app.services.storage.factory import StorageRegistry
from app.services.storage.keys import build_original_key
from app.services.vision import (
    BoundingBox,
    DetectedFace,
    FaceEmbeddingError,
    FaceEmbeddingResult,
    FaceLandmarks,
    FaceQualityResult,
    VisionModelManager,
    compute_file_sha256,
    cosine_similarity,
    get_model_spec,
    reset_vision_model_manager,
)
from app.tasks.photo_processing import process_photo_task, recover_stale_jobs_task
from tests.conftest import TEST_DATABASE_URL, csrf_headers, register_and_login

_REPO_MODELS_DIR = Path(__file__).resolve().parents[1] / "vision_models"


def _real_models_present() -> bool:
    for key in ("yunet_2026may", "sface_2021dec"):
        spec = get_model_spec(key)
        path = _REPO_MODELS_DIR / spec.filename
        if not path.is_file() or compute_file_sha256(path) != spec.sha256:
            return False
    return True


def _unit_vector(
    dim: int,
    hot_index: int,
    secondary: tuple[int, float] | None = None,
) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float32)
    vec[hot_index] = 1.0
    if secondary is not None:
        vec[secondary[0]] = secondary[1]
    vec = vec / np.linalg.norm(vec)
    return vec.astype(np.float32)


def _make_jpeg_bytes(width: int = 320, height: int = 240, *, seed: int = 7) -> bytes:
    rng = np.random.default_rng(seed)
    noise = rng.integers(40, 215, size=(height, width, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(noise, mode="RGB").save(buf, format="JPEG")
    return buf.getvalue()


def _make_detected_face(
    event_id: uuid.UUID,
    photo_id: uuid.UUID,
    *,
    x: float = 50.0,
    y: float = 40.0,
    w: float = 90.0,
    h: float = 110.0,
    score: float = 0.94,
) -> DetectedFace:
    row = np.array(
        [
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
        ],
        dtype=np.float32,
    )
    return DetectedFace(
        face_id=uuid.uuid4(),
        event_id=event_id,
        photo_id=photo_id,
        bbox=BoundingBox(x=x, y=y, width=w, height=h),
        landmarks=FaceLandmarks(
            right_eye=(float(row[4]), float(row[5])),
            left_eye=(float(row[6]), float(row[7])),
            nose_tip=(float(row[8]), float(row[9])),
            right_mouth=(float(row[10]), float(row[11])),
            left_mouth=(float(row[12]), float(row[13])),
        ),
        score=score,
        raw_processed_row=row,
        quality=FaceQualityResult(
            passed=True,
            face_width=w,
            face_height=h,
            min_dimension=min(w, h),
            in_bounds_ratio=1.0,
            eye_distance_px=0.4 * w,
            landmarks_valid=True,
            blur_score=120.0,
            brightness_mean=128.0,
            contrast_std=42.0,
            rejection_reasons=[],
        ),
        detection_model="yunet_2026may",
        detection_model_version="2026may",
        detected_at=datetime.now(UTC),
    )


def _make_face_embedding(
    vector: np.ndarray,
    *,
    version: str = "2021dec",
    checksum: str = "c" * 64,
    preprocessing: str = "v1_bgr_exif_l2",
    dimension: int = 128,
) -> FaceEmbeddingResult:
    norm = float(np.linalg.norm(vector)) if vector.size else 0.0
    return FaceEmbeddingResult(
        vector=vector.astype(np.float32),
        dimension=dimension,
        dtype="float32",
        l2_norm=norm,
        model_family="sface",
        model_version=version,
        model_checksum=checksum,
        preprocessing_version=preprocessing,
        normalization="l2",
    )


def _make_face_input(
    event_id: uuid.UUID,
    photo_id: uuid.UUID,
    vec: np.ndarray,
    *,
    x: float = 40.0,
    version: str = "2021dec",
    checksum: str = "c" * 64,
) -> FaceRecordInput:
    return FaceRecordInput(
        detected=_make_detected_face(event_id, photo_id, x=x),
        embedding=_make_face_embedding(vec, version=version, checksum=checksum),
    )


def _create_user_event_photo_sync(
    session,
    *,
    storage_dir: Path | None = None,
    storage_provider: str = "local",
    raw_bytes: bytes | None = None,
    filename: str = "group.jpg",
    registry: StorageRegistry | None = None,
    max_attempts: int = 3,
) -> tuple[User, Event, Photo, ProcessingJob]:
    user = User(
        name="Pipeline Org",
        email=f"org-{uuid.uuid4().hex[:8]}@uni.edu",
        password_hash=hash_password("StrongPass123!"),
    )
    session.add(user)
    session.flush()

    event = Event(
        organizer_id=user.id,
        name=f"Convocation {uuid.uuid4().hex[:6]}",
        event_date=datetime.now(UTC),
        public_slug=f"slug-{uuid.uuid4().hex[:10]}",
        status="active",
        storage_provider=storage_provider,
    )
    session.add(event)
    session.flush()

    photo_id = uuid.uuid4()
    payload = _make_jpeg_bytes() if raw_bytes is None else raw_bytes
    key = build_original_key(event.id, photo_id, "jpg")
    if registry is not None:
        registry.get_backend(storage_provider).save(key, payload, content_type="image/jpeg")
    elif storage_dir is not None and storage_provider == "local":
        dest = storage_dir / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)

    photo = Photo(
        id=photo_id,
        event_id=event.id,
        storage_provider=storage_provider,
        storage_key=key,
        original_filename=filename,
        file_hash=hashlib.sha256(payload).hexdigest(),
        mime_type="image/jpeg",
        file_size=len(payload),
        width=320,
        height=240,
        upload_status="verified",
        processing_status="QUEUED",
    )
    session.add(photo)
    session.flush()

    job = ProcessingJob(
        photo_id=photo.id,
        event_id=event.id,
        job_type="face_index",
        idempotency_key=build_job_idempotency_key("face_index", photo.id),
        status="QUEUED",
        attempts=0,
        max_attempts=max_attempts,
    )
    session.add(job)
    session.commit()
    return user, event, photo, job


class _StubModelBundleDetector:
    def __init__(self, rows: np.ndarray | None) -> None:
        self.rows = rows

    def setInputSize(self, _size: tuple[int, int]) -> None:  # noqa: N802
        return

    def detect(self, _image: np.ndarray) -> tuple[int, np.ndarray | None]:
        return 1, self.rows


class _StubModelBundleRecognizer:
    def __init__(self, vector_map: dict[int, np.ndarray] | None = None) -> None:
        self.vector_map = vector_map or {}
        self.call_idx = 0

    def alignCrop(self, _image: np.ndarray, _face_row: np.ndarray) -> np.ndarray:  # noqa: N802
        return np.full((112, 112, 3), 120, dtype=np.uint8)

    def feature(self, _crop: np.ndarray) -> np.ndarray:
        vec = self.vector_map.get(self.call_idx, _unit_vector(128, self.call_idx % 128))
        self.call_idx += 1
        return vec.reshape(1, 128)


def _stub_manager(
    tmp_path: Path,
    *,
    det_rows: np.ndarray | None,
    vec_map: dict[int, np.ndarray] | None = None,
) -> tuple[VisionModelManager, Settings]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    det_file = tmp_path / get_model_spec("yunet_2026may").filename
    rec_file = tmp_path / get_model_spec("sface_2021dec").filename
    det_file.write_bytes(b"stub-yunet")
    rec_file.write_bytes(b"stub-sface")
    settings = Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        vision_models_dir=str(tmp_path),
        vision_require_model_checksum=False,
        grabpic_local_storage_path=str(tmp_path / "storage"),
        celery_auto_enqueue_on_upload=False,
    )
    mgr = VisionModelManager(settings)
    det = _StubModelBundleDetector(det_rows)
    rec = _StubModelBundleRecognizer(vec_map)
    mgr._create_and_probe = lambda **_kwargs: (det, rec, 128)  # type: ignore[method-assign]
    return mgr, settings


def _row(x: float, y: float, w: float, h: float, score: float = 0.92) -> list[float]:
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


# ---------------------------------------------------------------------------
# 1. Embeddings Validation, pgvector Similarity, Compatibility & Isolation
# ---------------------------------------------------------------------------


async def test_pgvector_persistence_validation_similarity_and_event_isolation(
    clean_db: None,
) -> None:
    session_factory = get_sync_session_factory()
    with session_factory() as sync_db:
        _, event_a, photo_a1, _ = _create_user_event_photo_sync(sync_db)
        photo_a2 = Photo(
            id=uuid.uuid4(),
            event_id=event_a.id,
            storage_provider="local",
            storage_key=build_original_key(event_a.id, uuid.uuid4(), "jpg"),
            original_filename="solo.jpg",
            file_hash="b" * 64,
            mime_type="image/jpeg",
            file_size=1234,
            width=320,
            height=240,
            upload_status="verified",
            processing_status="QUEUED",
        )
        sync_db.add(photo_a2)
        sync_db.flush()

        _, event_b, photo_b1, _ = _create_user_event_photo_sync(sync_db)

        # Reject invalid vectors before any Face row reaches PostgreSQL
        for bad_vec, expected_code in [
            (np.zeros(128, dtype=np.float32), "zero_embedding_vector"),
            (np.array([np.nan] + [1.0] * 127, dtype=np.float32), "non_finite_embedding"),
            (np.ones(64, dtype=np.float32), "embedding_dimension_mismatch"),
        ]:
            bad_input = FaceRecordInput(
                detected=_make_detected_face(event_a.id, photo_a1.id),
                embedding=_make_face_embedding(bad_vec, dimension=int(bad_vec.shape[0])),
            )
            with pytest.raises(FaceEmbeddingError) as exc_info:
                persist_photo_faces_sync(
                    sync_db,
                    photo=photo_a1,
                    face_inputs=[bad_input],
                    expected_dimension=128,
                )
            assert exc_info.value.error_code == expected_code

        # Persist deterministic unit vectors across event_a and event_b
        v_target = _unit_vector(128, 0)
        v_close = _unit_vector(128, 0, secondary=(1, 0.3))
        v_ortho = _unit_vector(128, 5)

        persist_photo_faces_sync(
            sync_db,
            photo=photo_a1,
            face_inputs=[
                _make_face_input(event_a.id, photo_a1.id, v_close, x=20.0),
                _make_face_input(event_a.id, photo_a1.id, v_ortho, x=150.0),
            ],
        )
        persist_photo_faces_sync(
            sync_db,
            photo=photo_a2,
            face_inputs=[_make_face_input(event_a.id, photo_a2.id, v_target, x=60.0)],
        )
        # Identical target vector placed inside Event B must remain isolated!
        persist_photo_faces_sync(
            sync_db,
            photo=photo_b1,
            face_inputs=[_make_face_input(event_b.id, photo_b1.id, v_target, x=60.0)],
        )
        sync_db.commit()

        # Verify pgvector cosine metric consistency & event_id scoping
        matches_a = search_event_faces_exact_sync(
            sync_db,
            event_id=event_a.id,
            query_vector=v_target,
            model_family="sface",
            model_version="2021dec",
            model_checksum="c" * 64,
            preprocessing_version="v1_bgr_exif_l2",
            min_similarity=0.5,
        )
        assert [m.photo_id for m in matches_a] == [photo_a2.id, photo_a1.id]
        assert all(m.event_id == event_a.id for m in matches_a)
        assert pytest.approx(matches_a[0].similarity, abs=1e-4) == 1.0
        assert pytest.approx(matches_a[1].similarity, abs=1e-4) == cosine_similarity(
            v_target, v_close
        )
        assert not hasattr(matches_a[0], "embedding")

        # Verify zero-vector search query is blocked cleanly
        with pytest.raises(FaceEmbeddingError) as zero_query_err:
            search_event_faces_exact_sync(
                sync_db,
                event_id=event_a.id,
                query_vector=np.zeros(128, dtype=np.float32),
                model_family="sface",
                model_version="2021dec",
                model_checksum="c" * 64,
                preprocessing_version="v1_bgr_exif_l2",
            )
        assert zero_query_err.value.error_code == "zero_embedding_vector"

        # Incompatible model checksum / version must be rejected rather than silently mixed
        with pytest.raises(FaceEmbeddingError) as compat_err:
            search_event_faces_exact_sync(
                sync_db,
                event_id=event_a.id,
                query_vector=v_target,
                model_family="sface",
                model_version="2025new",
                model_checksum="f" * 64,
                preprocessing_version="v1_bgr_exif_l2",
            )
        assert compat_err.value.error_code == "incompatible_embedding_model"


async def test_async_vector_search_and_event_cascade_deletion(
    db_session: AsyncSession,
    clean_db: None,
) -> None:
    session_factory = get_sync_session_factory()
    with session_factory() as sync_db:
        _, event_a, photo_a1, _ = _create_user_event_photo_sync(sync_db)
        vec = _unit_vector(128, 3)
        persist_photo_faces_sync(
            sync_db,
            photo=photo_a1,
            face_inputs=[_make_face_input(event_a.id, photo_a1.id, vec)],
        )
        sync_db.commit()

    compat = await check_event_embedding_compatibility_async(
        db_session,
        event_id=event_a.id,
        model_family="sface",
        model_version="2021dec",
        model_checksum="c" * 64,
        embedding_dimension=128,
        preprocessing_version="v1_bgr_exif_l2",
    )
    assert compat.compatible is True
    assert compat.total_faces == 1

    async_matches = await search_event_faces_exact_async(
        db_session,
        event_id=event_a.id,
        query_vector=vec,
        model_family="sface",
        model_version="2021dec",
        model_checksum="c" * 64,
        preprocessing_version="v1_bgr_exif_l2",
        min_similarity=0.8,
    )
    assert len(async_matches) == 1
    assert async_matches[0].photo_id == photo_a1.id

    # Deleting parent photo cascades and removes all associated face embeddings
    photo_obj = await db_session.get(Photo, photo_a1.id)
    assert photo_obj is not None
    await db_session.delete(photo_obj)
    await db_session.commit()
    remaining_faces = (
        await db_session.execute(
            select(func.count(Face.id)).where(Face.event_id == event_a.id)
        )
    ).scalar_one()
    assert remaining_faces == 0


# ---------------------------------------------------------------------------
# 2. Pipeline Execution, Idempotency, Failures, Retries & Stuck-Job Recovery
# ---------------------------------------------------------------------------


def test_pipeline_multi_face_partial_no_faces_and_idempotency(
    clean_db: None,
    tmp_path: Path,
) -> None:
    session_factory = get_sync_session_factory()
    det_rows = np.array(
        [
            _row(20, 40, 80, 100, 0.96),
            _row(180, 40, 80, 100, 0.93),
            _row(280, 160, 12, 14, 0.89),  # Too small (< min_face_size=24) -> partial reject
        ],
        dtype=np.float32,
    )
    mgr, cfg = _stub_manager(tmp_path, det_rows=det_rows)
    storage_dir = cfg.local_storage_root
    registry = StorageRegistry(cfg)

    with session_factory() as db:
        _, event_id_owner, photo, _ = _create_user_event_photo_sync(
            db, storage_dir=storage_dir, registry=registry
        )
        photo_id = photo.id
        event_owner_id = event_id_owner.id
        # Duplicate job creation returns exact existing canonical job without inserting 2nd row
        dup_job = ensure_processing_job_for_photo_sync(
            db, photo_id=photo_id, event_id=event_owner_id
        )
        job_count = db.execute(
            select(func.count(ProcessingJob.id)).where(ProcessingJob.photo_id == photo_id)
        ).scalar_one()
        assert job_count == 1
        assert dup_job.photo_id == photo_id

        # DB unique constraint also blocks direct duplicate insert
        db.add(
            ProcessingJob(
                photo_id=photo_id,
                event_id=event_owner_id,
                job_type="face_index",
                idempotency_key=build_job_idempotency_key("face_index", photo_id),
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    res1 = process_photo_job_sync(
        session_factory,
        photo_id=photo_id,
        task_id="celery-task-1",
        worker_name="worker-a",
        storage_registry=registry,
        model_manager=mgr,
        settings=cfg,
    )
    assert res1.status == "PARTIALLY_COMPLETED"
    assert res1.outcome == "processed"
    assert res1.faces_detected == 2
    assert res1.faces_rejected == 1

    # Duplicate delivery after completion MUST be a no-op with zero duplicate Face rows
    res2 = process_photo_job_sync(
        session_factory,
        photo_id=photo_id,
        task_id="celery-task-2",
        worker_name="worker-b",
        storage_registry=registry,
        model_manager=mgr,
        settings=cfg,
    )
    assert res2.outcome == "idempotent_already_completed"
    with session_factory() as db:
        assert (
            db.execute(select(func.count(Face.id)).where(Face.photo_id == photo_id)).scalar_one()
            == 2
        )

    # Zero-face photo marks COMPLETED_NO_FACES while preserving original bytes in storage
    mgr_empty, _ = _stub_manager(tmp_path / "empty", det_rows=None)
    with session_factory() as db:
        _, _, empty_photo, _ = _create_user_event_photo_sync(
            db, storage_dir=storage_dir, registry=registry
        )
        empty_photo_id = empty_photo.id
        empty_storage_key = empty_photo.storage_key
    res_empty = process_photo_job_sync(
        session_factory,
        photo_id=empty_photo_id,
        storage_registry=registry,
        model_manager=mgr_empty,
        settings=cfg,
    )
    assert res_empty.status == "COMPLETED_NO_FACES"
    assert res_empty.faces_detected == 0
    assert registry.get_backend("local").exists(empty_storage_key)

    # All faces failing alignment/extraction cleanly -> COMPLETED_NO_FACES
    # Partial alignment failure on 1 of 2 usable faces -> PARTIALLY_COMPLETED (1 face kept)
    class _PartialFailRecognizer(_StubModelBundleRecognizer):
        def __init__(self) -> None:
            super().__init__()
            self.align_calls = 0

        def alignCrop(self, _image: np.ndarray, _face_row: np.ndarray) -> np.ndarray:  # noqa: N802
            self.align_calls += 1
            if self.align_calls == 2:
                raise RuntimeError("simulated per-face alignCrop warp failure")
            return np.full((112, 112, 3), 120, dtype=np.uint8)

    part_rows = np.array(
        [_row(30, 40, 80, 100, 0.95), _row(170, 40, 80, 100, 0.91)],
        dtype=np.float32,
    )
    mgr_align_part, cfg_align_part = _stub_manager(
        tmp_path / "align_part",
        det_rows=part_rows,
    )
    det_partial = _StubModelBundleDetector(part_rows)
    rec_partial = _PartialFailRecognizer()
    mgr_align_part._bundle = None
    mgr_align_part._create_and_probe = (  # type: ignore[method-assign]
        lambda **_kw: (det_partial, rec_partial, 128)
    )
    with session_factory() as db:
        _, _, align_part_photo, _ = _create_user_event_photo_sync(
            db, storage_dir=storage_dir, registry=registry
        )
        align_part_id = align_part_photo.id
    res_align_part = process_photo_job_sync(
        session_factory,
        photo_id=align_part_id,
        storage_registry=registry,
        model_manager=mgr_align_part,
        settings=cfg,
    )
    assert res_align_part.status == "PARTIALLY_COMPLETED"
    assert res_align_part.faces_detected == 1
    assert res_align_part.faces_rejected == 1


def test_pipeline_crash_after_face_insert_and_stuck_job_recovery(
    clean_db: None,
    tmp_path: Path,
) -> None:
    """Verify stuck-job timeout recovery prevents duplicate faces if worker crashes mid-commit."""
    session_factory = get_sync_session_factory()
    det_rows = np.array(
        [_row(30, 40, 80, 100, 0.95), _row(170, 40, 80, 100, 0.91)],
        dtype=np.float32,
    )
    mgr, cfg = _stub_manager(tmp_path, det_rows=det_rows)
    registry = StorageRegistry(cfg)

    with session_factory() as db:
        _, event_obj, photo, job = _create_user_event_photo_sync(
            db, storage_dir=cfg.local_storage_root, registry=registry, max_attempts=3
        )
        # Simulate crash where faces were persisted earlier, but job was left PROCESSING & stale
        persist_photo_faces_sync(
            db,
            photo=photo,
            face_inputs=[
                _make_face_input(event_obj.id, photo.id, _unit_vector(128, 0), x=30.0),
                _make_face_input(event_obj.id, photo.id, _unit_vector(128, 1), x=170.0),
            ],
        )
        old_ts = datetime.now(UTC) - timedelta(seconds=900)
        job.status = "PROCESSING"
        job.attempts = 1
        job.celery_task_id = "dead-task-1"
        job.started_at = old_ts
        job.heartbeat_at = old_ts
        photo.processing_status = "PROCESSING"
        db.commit()

    published: list[str] = []

    class _FakeCelery:
        def send_task(self, _name: str, args=None, **_kwargs):
            published.append(args[0])
            return SimpleNamespace(id="requeued-1")

    summary = recover_stuck_and_pending_jobs_sync(
        session_factory,
        stuck_after_seconds=300,
        dispatch_to_broker=True,
        settings=cfg,
        celery_override=_FakeCelery(),
    )
    assert summary.stuck_reset_to_retrying == 1
    assert summary.requeued_to_broker == 1
    assert str(photo.id) in published

    # Re-running the recovered job completes idempotently with exact 2 faces (NO duplicates!)
    recovered_res = process_photo_job_sync(
        session_factory,
        photo_id=photo.id,
        task_id="recovered-task-2",
        storage_registry=registry,
        model_manager=mgr,
        settings=cfg,
    )
    assert recovered_res.status == "COMPLETED"
    assert recovered_res.faces_detected == 2
    with session_factory() as db:
        assert (
            db.execute(select(func.count(Face.id)).where(Face.photo_id == photo.id)).scalar_one()
            == 2
        )


def test_pipeline_failures_backoff_model_degraded_storage_s3_and_redis_outage(
    clean_db: None,
    tmp_path: Path,
    s3_test_bucket: dict[str, str],
) -> None:
    session_factory = get_sync_session_factory()
    det_rows = np.array([_row(40, 40, 90, 110, 0.95)], dtype=np.float32)
    mgr, base_cfg = _stub_manager(tmp_path, det_rows=det_rows)

    cfg = Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        vision_models_dir=str(tmp_path),
        vision_require_model_checksum=False,
        grabpic_local_storage_path=str(tmp_path / "storage"),
        s3_endpoint_url=s3_test_bucket["endpoint_url"],
        s3_access_key_id=s3_test_bucket["access_key_id"],
        s3_secret_access_key=s3_test_bucket["secret_access_key"],
        s3_bucket_name=s3_test_bucket["bucket_name"],
        s3_region=s3_test_bucket["region"],
        processing_job_max_attempts=3,
        processing_retry_backoff_base_seconds=10,
        processing_retry_backoff_max_seconds=40,
        celery_auto_enqueue_on_upload=False,
    )
    registry = StorageRegistry(cfg)

    # 1. Verify exponential backoff curve
    assert compute_retry_delay_seconds(1, base_seconds=10, max_seconds=40) == 10
    assert compute_retry_delay_seconds(2, base_seconds=10, max_seconds=40) == 20
    assert compute_retry_delay_seconds(3, base_seconds=10, max_seconds=40) == 40
    assert compute_retry_delay_seconds(6, base_seconds=10, max_seconds=40) == 40

    # 2. Verify Cloud S3 photo processing end-to-end
    with session_factory() as db:
        _, _, s3_photo, _ = _create_user_event_photo_sync(
            db, storage_provider="s3", registry=registry
        )
    s3_res = process_photo_job_sync(
        session_factory,
        photo_id=s3_photo.id,
        storage_registry=registry,
        model_manager=mgr,
        settings=cfg,
    )
    assert s3_res.status == "COMPLETED"
    assert s3_res.faces_detected == 1

    # 3. Permanent corrupt image fails in 1 attempt with retryable=False (never retries infinitely)
    with session_factory() as db:
        _, _, bad_photo, _ = _create_user_event_photo_sync(
            db,
            storage_provider="local",
            raw_bytes=b"corrupt-non-image-stream",
            registry=registry,
        )
    bad_res = process_photo_job_sync(
        session_factory,
        photo_id=bad_photo.id,
        storage_registry=registry,
        model_manager=mgr,
        settings=cfg,
    )
    assert bad_res.status == "FAILED"
    assert bad_res.attempts == 1
    assert bad_res.retryable is False
    assert bad_res.should_retry is False
    # Subsequent delivery respects terminal non-retryable FAILED state
    assert (
        process_photo_job_sync(
            session_factory,
            photo_id=bad_photo.id,
            storage_registry=registry,
            model_manager=mgr,
            settings=cfg,
        ).outcome
        == "terminal_already_failed"
    )

    # 4. Storage retrieval failure retries with exponential backoff then terminates at max_attempts
    with session_factory() as db:
        _, _, missing_obj_photo, _ = _create_user_event_photo_sync(
            db, storage_provider="local", registry=None, max_attempts=3
        )
    for expected_attempt, expected_status, expected_retry, expected_delay in [
        (1, "RETRYING", True, 10),
        (2, "RETRYING", True, 20),
        (3, "FAILED", False, 0),
    ]:
        r = process_photo_job_sync(
            session_factory,
            photo_id=missing_obj_photo.id,
            storage_registry=registry,
            model_manager=mgr,
            settings=cfg,
        )
        assert r.attempts == expected_attempt
        assert r.status == expected_status
        assert r.should_retry is expected_retry
        assert r.retry_countdown == expected_delay

    # 5. Model loading failure marks worker degraded and preserves QUEUED jobs cleanly
    reset_vision_model_manager()
    missing_dir = tmp_path / "missing_weights"
    missing_dir.mkdir()
    degraded_cfg = Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        vision_models_dir=str(missing_dir),
        vision_require_model_checksum=True,
    )
    degraded_mgr = VisionModelManager(degraded_cfg)
    with session_factory() as db:
        _, _, healthy_photo, _ = _create_user_event_photo_sync(
            db, storage_provider="local", registry=registry
        )
    deg_res = process_photo_job_sync(
        session_factory,
        photo_id=healthy_photo.id,
        storage_registry=registry,
        model_manager=degraded_mgr,
        settings=cfg,
    )
    assert degraded_mgr.is_degraded is True
    assert deg_res.status == "QUEUED"
    assert deg_res.outcome == "worker_model_degraded"
    assert deg_res.attempts == 0

    # 6. Database failure classification check
    code, msg, retryable = classify_processing_error(
        OperationalError("stmt", {}, Exception("connection lost"))
    )
    assert code == "transient_backend_error"
    assert retryable is True
    assert "Traceback" not in msg

    # 7. Redis broker outage during enqueue fails open cleanly (returns None, preserves DB job)
    down_cfg = Settings(
        _env_file=None,
        celery_broker_url="redis://127.0.0.1:59999/1",
        celery_result_backend="redis://127.0.0.1:59999/2",
        celery_broker_connect_timeout_seconds=0.2,
    )
    assert enqueue_photo_processing(healthy_photo.id, settings=down_cfg) is None


# ---------------------------------------------------------------------------
# 3. Real OpenCV Zoo Inference + Celery Task & Redis Queue Smoke Test
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not _real_models_present(),
    reason="Verified OpenCV Zoo YuNet & SFace ONNX weights not present on disk",
)
def test_real_model_celery_task_and_live_redis_enqueue(
    clean_db: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run Celery task directly in eager mode with real YuNet/SFace weights and test Redis push."""
    reset_vision_model_manager()
    real_cfg = Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(tmp_path / "real_storage"),
        vision_models_dir=str(_REPO_MODELS_DIR),
        vision_require_model_checksum=True,
        vision_use_gpu=False,
        celery_auto_enqueue_on_upload=True,
    )
    registry = StorageRegistry(real_cfg)
    mgr = VisionModelManager(real_cfg)
    assert mgr.ensure_loaded().inspected_embedding_dimension == 128

    session_factory = get_sync_session_factory()
    with session_factory() as db:
        _, _, photo, _ = _create_user_event_photo_sync(
            db, storage_provider="local", registry=registry
        )

    # Patch module-level helpers used by Celery task wrapper to use isolated tmp_path config
    monkeypatch.setattr("app.tasks.photo_processing.get_settings", lambda: real_cfg)
    monkeypatch.setattr(
        "app.tasks.photo_processing.get_sync_session_factory",
        lambda: session_factory,
    )

    res = process_photo_job_sync(
        session_factory,
        photo_id=photo.id,
        task_id="eager-real-1",
        worker_name="real-cpu-worker",
        storage_registry=registry,
        model_manager=mgr,
        settings=real_cfg,
    )
    assert res.status == "COMPLETED_NO_FACES"
    assert res.faces_detected == 0

    # Real SFace alignCrop + feature extraction -> persist -> pgvector exact query roundtrip
    synthetic_face = _make_detected_face(photo.event_id, photo.id)
    from app.services.vision import align_face, extract_face_embedding, preprocess_image_bytes

    raw_bytes = registry.get_backend("local").get(photo.storage_key)
    pre = preprocess_image_bytes(raw_bytes, settings=real_cfg)
    aligned = align_face(
        pre.bgr_image,
        face_row=synthetic_face.raw_processed_row,
        model_manager=mgr,
        settings=real_cfg,
    )
    real_emb = extract_face_embedding(aligned, model_manager=mgr, settings=real_cfg)
    with session_factory() as sync_db:
        photo_obj = sync_db.get(Photo, photo.id)
        assert photo_obj is not None
        persist_photo_faces_sync(
            sync_db,
            photo=photo_obj,
            face_inputs=[FaceRecordInput(detected=synthetic_face, embedding=real_emb)],
            expected_dimension=128,
        )
        sync_db.commit()
        real_matches = search_event_faces_exact_sync(
            sync_db,
            event_id=photo_obj.event_id,
            query_vector=real_emb.vector,
            model_family=real_emb.model_family,
            model_version=real_emb.model_version,
            model_checksum=real_emb.model_checksum,
            preprocessing_version=real_emb.preprocessing_version,
        )
        assert len(real_matches) == 1
        assert pytest.approx(real_matches[0].similarity, abs=1e-4) == 1.0

    # Test Celery task entrypoint & stale-job recovery task directly
    rec_out = recover_stale_jobs_task(stuck_after_seconds=300, dispatch_to_broker=False)
    assert rec_out["stuck_reset_to_retrying"] == 0

    # Simulate DB-queued job recovered after broker outage and dispatched to live Redis
    redis_client = Redis.from_url(real_cfg.celery_broker_url)
    try:
        redis_client.delete("grabpic_phase2_jobs")
        with session_factory() as sync_db:
            _, _, queued_after_outage, _ = _create_user_event_photo_sync(
                sync_db, storage_provider="local", registry=registry
            )
            queued_id = queued_after_outage.id
        rec_dispatch = recover_stuck_and_pending_jobs_sync(
            session_factory,
            stuck_after_seconds=300,
            dispatch_to_broker=True,
            settings=real_cfg,
        )
        assert rec_dispatch.requeued_to_broker >= 1
        assert redis_client.llen("grabpic_phase2_jobs") >= 1
        assert enqueue_photo_processing(queued_id, settings=real_cfg) is not None
    finally:
        redis_client.delete("grabpic_phase2_jobs")
        redis_client.close()

    # Eager Celery task execution (reprocessing photo cleanly via Celery apply)
    eager_res = process_photo_task.apply(args=[str(photo.id)], kwargs={"force_reprocess": True})
    payload = eager_res.get()
    assert payload["status"] == "COMPLETED_NO_FACES"
    assert celery_app.conf.task_acks_late is True


# ---------------------------------------------------------------------------
# 4. DB Progress Counts, Non-Vector Responses & Organizer Manual Retry APIs
# ---------------------------------------------------------------------------


async def test_api_progress_tracking_face_stats_manual_retry_and_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    await register_and_login(client, email="prog@uni.edu")
    headers = csrf_headers(client)
    ev_resp = await client.post(
        "/api/events",
        json={
            "name": "Progress Event",
            "event_date": "2026-12-20T10:00:00Z",
            "storage_provider": "local",
        },
        headers=headers,
    )
    assert ev_resp.status_code == 201
    event_id = uuid.UUID(ev_resp.json()["id"])

    # Upload 3 valid images
    upload = await client.post(
        f"/api/events/{event_id}/photos",
        files=[
            ("files", ("p1.jpg", _make_jpeg_bytes(seed=1), "image/jpeg")),
            ("files", ("p2.jpg", _make_jpeg_bytes(seed=2), "image/jpeg")),
            ("files", ("p3.jpg", _make_jpeg_bytes(seed=3), "image/jpeg")),
        ],
        headers=headers,
    )
    assert upload.status_code == 200
    photo_ids = [uuid.UUID(item["photo_id"]) for item in upload.json()["items"]]

    # Seed realistic DB states: p1 COMPLETED (2 faces), p2 PARTIALLY_COMPLETED (1 face), p3 FAILED
    session_factory = get_sync_session_factory()
    with session_factory() as sync_db:
        p1 = sync_db.get(Photo, photo_ids[0])
        p2 = sync_db.get(Photo, photo_ids[1])
        assert p1 is not None and p2 is not None

        persist_photo_faces_sync(
            sync_db,
            photo=p1,
            face_inputs=[
                _make_face_input(event_id, p1.id, _unit_vector(128, 0), x=10.0),
                _make_face_input(event_id, p1.id, _unit_vector(128, 1), x=120.0),
            ],
        )
        p1.processing_status = "COMPLETED"
        p1.faces_count = 2
        p1.processed_at = datetime.now(UTC)

        persist_photo_faces_sync(
            sync_db,
            photo=p2,
            face_inputs=[_make_face_input(event_id, p2.id, _unit_vector(128, 2), x=40.0)],
        )
        p2.processing_status = "PARTIALLY_COMPLETED"
        p2.faces_count = 1
        p2.processed_at = datetime.now(UTC)

        sync_db.execute(
            update(ProcessingJob)
            .where(ProcessingJob.photo_id == p1.id)
            .values(status="COMPLETED", faces_detected_count=2, attempts=1)
        )
        sync_db.execute(
            update(ProcessingJob)
            .where(ProcessingJob.photo_id == p2.id)
            .values(status="PARTIALLY_COMPLETED", faces_detected_count=1, faces_rejected_count=2)
        )
        sync_db.execute(
            update(Photo)
            .where(Photo.id == photo_ids[2])
            .values(
                processing_status="FAILED",
                processing_error_code="storage_error",
                processing_error_message="Temporary outage",
            )
        )
        sync_db.execute(
            update(ProcessingJob)
            .where(ProcessingJob.photo_id == photo_ids[2])
            .values(
                status="FAILED",
                attempts=3,
                retryable=True,
                error_code="storage_error",
                last_error="Temporary outage",
            )
        )
        sync_db.commit()

    # Check direct DB progress counts
    counts = await get_event_processing_progress_async(db_session, event_id=event_id)
    assert counts["total_photos"] == 3
    assert counts["completed"] == 1
    assert counts["partially_completed"] == 1
    assert counts["failed"] == 1
    assert counts["total_detected_faces"] == 3
    assert counts["total_rejected_faces"] == 2

    # API GET /api/events/{id}/processing-status (zero fabricated percentages!)
    st_resp = await client.get(f"/api/events/{event_id}/processing-status")
    assert st_resp.status_code == 200
    st = st_resp.json()
    assert st["total_photos"] == 3
    assert st["completed"] == 1
    assert st["partially_completed"] == 1
    assert st["failed"] == 1
    assert st["total_detected_faces"] == 3
    assert "percent" not in st
    assert "progress_percentage" not in st

    # API GET /api/events/{id}/processing-jobs
    jobs_resp = await client.get(f"/api/events/{event_id}/processing-jobs?status=FAILED")
    assert jobs_resp.status_code == 200
    assert jobs_resp.json()["total"] == 1
    assert jobs_resp.json()["items"][0]["error_code"] == "storage_error"

    # API GET /api/photos/{photo_id}/processing-status MUST NOT expose raw embeddings
    p1_resp = await client.get(f"/api/photos/{photo_ids[0]}/processing-status")
    assert p1_resp.status_code == 200
    p1_data = p1_resp.json()
    assert p1_data["faces_count"] == 2
    assert len(p1_data["faces"]) == 2
    assert "embedding" not in p1_data["faces"][0]
    assert p1_data["faces"][0]["embedding_dimension"] == 128

    # API GET /api/events/{id}/face-statistics
    stats_resp = await client.get(f"/api/events/{event_id}/face-statistics")
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    assert stats["total_faces"] == 3
    assert stats["photos_with_faces"] == 2
    assert stats["max_faces_in_photo"] == 2
    assert len(stats["models_in_use"]) == 1
    assert stats["models_in_use"][0]["model_family"] == "sface"

    # Manual retry resets p3 cleanly to QUEUED and attempts=0
    retry_resp = await client.post(
        f"/api/photos/{photo_ids[2]}/retry",
        headers=headers,
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["status"] == "QUEUED"

    p3_after = (await client.get(f"/api/photos/{photo_ids[2]}/processing-status")).json()
    assert p3_after["processing_status"] == "QUEUED"
    assert p3_after["job"]["attempts"] == 0
    assert p3_after["job"]["last_error"] is None

    # Mark p3 FAILED again and verify batch event retry-failed endpoint
    with session_factory() as sync_db:
        sync_db.execute(
            update(Photo).where(Photo.id == photo_ids[2]).values(processing_status="FAILED")
        )
        sync_db.commit()
    batch_retry = await client.post(
        f"/api/events/{event_id}/processing-jobs/retry-failed",
        headers=headers,
    )
    assert batch_retry.status_code == 200
    assert batch_retry.json()["requeued_count"] == 1

    # Cross-organizer isolation check
    await register_and_login(client, email="intruder-part2@uni.edu")
    assert (await client.get(f"/api/events/{event_id}/processing-status")).status_code == 403
    assert (await client.get(f"/api/photos/{photo_ids[0]}/processing-status")).status_code == 403
    assert (
        await client.post(
            f"/api/photos/{photo_ids[2]}/retry",
            headers=csrf_headers(client),
        )
    ).status_code == 403
