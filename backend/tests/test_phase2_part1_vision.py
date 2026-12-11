"""Phase 2 Part 1 Gate Tests: Model loading, licensing, preprocessing, detection & quality."""

from __future__ import annotations

import hashlib
import io
import struct
import uuid
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image

from app.core.config import Settings
from app.services.vision import (
    REGISTERED_MODELS,
    AlignedFace,
    DetectionResult,
    FaceAlignmentError,
    FaceDetectionError,
    FaceEmbeddingError,
    ImageDecodeError,
    ImageValidationError,
    ModelVerificationError,
    PreprocessingConfig,
    QualityConfig,
    VisionModelManager,
    align_face,
    assess_face_quality,
    check_embedding_compatibility,
    compute_file_sha256,
    cosine_similarity,
    deduplicate_detection_rows,
    detect_faces,
    extract_face_embedding,
    get_model_spec,
    list_registered_models,
    managed_temp_dir,
    preprocess_image_bytes,
    reset_vision_model_manager,
    validate_alignment_inputs,
    validate_embedding_vector,
    validate_raw_detection_row,
    verify_model_file,
)
from app.services.vision.exceptions import DecompressionBombError

_REPO_MODELS_DIR = Path(__file__).resolve().parents[1] / "vision_models"


def _real_models_verified_on_disk() -> bool:
    for key in ("yunet_2026may", "sface_2021dec"):
        spec = get_model_spec(key)
        path = _REPO_MODELS_DIR / spec.filename
        if not path.is_file() or path.stat().st_size != spec.expected_size_bytes:
            return False
        if compute_file_sha256(path) != spec.sha256:
            return False
    return True


def _make_textured_rgb(width: int = 320, height: int = 240, *, blur: bool = False) -> np.ndarray:
    """Create deterministic textured RGB image suitable for Laplacian sharpness checks."""
    rng = np.random.default_rng(42)
    base = np.full((height, width, 3), 120, dtype=np.uint8)
    noise = rng.integers(30, 225, size=(height, width, 3), dtype=np.uint8)
    img = cv2.addWeighted(base, 0.3, noise, 0.7, 0.0)
    if blur:
        img = cv2.GaussianBlur(img, (35, 35), sigmaX=12.0)
    return img


def _encode_image_bytes(
    arr_rgb: np.ndarray,
    *,
    fmt: str = "JPEG",
    mode: str | None = None,
    exif_orientation: int | None = None,
) -> bytes:
    pil_img = Image.fromarray(arr_rgb)
    if mode is not None:
        pil_img = pil_img.convert(mode)
    buf = io.BytesIO()
    save_kwargs: dict[str, object] = {}
    if exif_orientation is not None:
        exif = pil_img.getexif()
        exif[274] = exif_orientation
        save_kwargs["exif"] = exif.tobytes()
    if fmt == "PNG" and mode == "P":
        pil_img.save(buf, format=fmt, transparency=0)
    else:
        pil_img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def _make_face_row(
    x: float,
    y: float,
    w: float,
    h: float,
    score: float = 0.92,
) -> list[float]:
    return [
        x,
        y,
        w,
        h,
        x + 0.30 * w,
        y + 0.35 * h,
        x + 0.70 * w,
        y + 0.35 * h,
        x + 0.50 * w,
        y + 0.55 * h,
        x + 0.35 * w,
        y + 0.78 * h,
        x + 0.65 * w,
        y + 0.78 * h,
        score,
    ]


class _FakeDetector:
    def __init__(self, rows: np.ndarray | None = None, *, raise_exc: Exception | None = None):
        self.rows = rows
        self.raise_exc = raise_exc
        self.input_sizes: list[tuple[int, int]] = []

    def setInputSize(self, size: tuple[int, int]) -> None:  # noqa: N802
        self.input_sizes.append(size)

    def detect(self, image: np.ndarray) -> tuple[int, np.ndarray | None]:
        if self.raise_exc is not None:
            raise self.raise_exc
        return 1, self.rows


class _FakeRecognizer:
    def __init__(self, embedding_dim: int = 128, feature_vec: np.ndarray | None = None):
        self.embedding_dim = embedding_dim
        self.feature_vec = feature_vec

    def alignCrop(self, image: np.ndarray, face_row: np.ndarray) -> np.ndarray:  # noqa: N802
        crop = np.full((112, 112, 3), 128, dtype=np.uint8)
        crop[20:90, 20:90] = 200
        return crop

    def feature(self, crop: np.ndarray) -> np.ndarray:
        if self.feature_vec is not None:
            return self.feature_vec
        vec = np.arange(1, self.embedding_dim + 1, dtype=np.float32)
        return vec.reshape(1, self.embedding_dim)


def _make_stub_manager(
    tmp_path: Path,
    *,
    detector: _FakeDetector,
    recognizer: _FakeRecognizer | None = None,
    require_checksum: bool = False,
) -> VisionModelManager:
    det_path = tmp_path / get_model_spec("yunet_2026may").filename
    rec_path = tmp_path / get_model_spec("sface_2021dec").filename
    det_path.write_bytes(b"stub-det")
    rec_path.write_bytes(b"stub-rec")
    rec = recognizer or _FakeRecognizer()
    settings = Settings(
        _env_file=None,
        vision_models_dir=str(tmp_path),
        vision_require_model_checksum=require_checksum,
        vision_use_gpu=False,
    )
    manager = VisionModelManager(settings)
    manager._create_and_probe = lambda **_kwargs: (detector, rec, rec.embedding_dim)  # type: ignore[method-assign]
    return manager


# ---------------------------------------------------------------------------
# A. Model Registry, Checksums, Worker Singleton & CPU/GPU Fallback Tests
# ---------------------------------------------------------------------------


def test_model_registry_specs_and_licenses_are_pinned() -> None:
    models = list_registered_models()
    keys = {m.model_key for m in models}
    assert keys == {"yunet_2026may", "yunet_2023mar", "sface_2021dec"}

    yunet = get_model_spec("yunet_2026may")
    sface = get_model_spec("sface_2021dec")
    assert yunet.license_name == "MIT"
    assert sface.license_name == "Apache-2.0"
    assert len(yunet.sha256) == 64
    assert len(sface.sha256) == 64
    assert sface.output_dimension == 128
    assert REGISTERED_MODELS["yunet_2026may"].source_commit == sface.source_commit

    with pytest.raises(ModelVerificationError) as exc_info:
        get_model_spec("unknown_model_v99")
    assert exc_info.value.error_code == "unknown_vision_model"


def test_verify_model_file_detects_missing_corrupt_and_changed_checksum(tmp_path: Path) -> None:
    spec = get_model_spec("yunet_2026may")
    with pytest.raises(ModelVerificationError) as missing_exc:
        verify_model_file(spec, tmp_path, require_checksum=True)
    assert missing_exc.value.error_code == "vision_model_missing"

    model_file = tmp_path / spec.filename
    model_file.write_bytes(b"")
    with pytest.raises(ModelVerificationError) as empty_exc:
        verify_model_file(spec, tmp_path, require_checksum=True)
    assert empty_exc.value.error_code == "vision_model_corrupt"

    model_file.write_bytes(b"corrupted-model-payload")
    with pytest.raises(ModelVerificationError) as bad_sha_exc:
        verify_model_file(spec, tmp_path, require_checksum=True)
    assert bad_sha_exc.value.error_code == "vision_model_checksum_mismatch"

    path, digest = verify_model_file(spec, tmp_path, require_checksum=False)
    assert path == model_file.resolve()
    assert digest == hashlib.sha256(b"corrupted-model-payload").hexdigest()


def test_model_manager_marks_worker_degraded_and_loads_once_per_process(tmp_path: Path) -> None:
    reset_vision_model_manager()
    settings = Settings(
        _env_file=None,
        vision_models_dir=str(tmp_path),
        vision_require_model_checksum=True,
    )
    manager = VisionModelManager(settings)
    initial_health = manager.get_health()
    assert initial_health.healthy is False
    assert initial_health.degraded is False

    # Missing model files must mark worker degraded without silently succeeding
    with pytest.raises(ModelVerificationError):
        manager.ensure_loaded()
    degraded_health = manager.get_health()
    assert degraded_health.healthy is False
    assert degraded_health.degraded is True
    assert degraded_health.load_attempts == 1
    assert manager.is_degraded is True

    # Write dummy files + disable checksum + count _create_and_probe calls
    (tmp_path / get_model_spec("yunet_2026may").filename).write_bytes(b"yunet-bytes")
    (tmp_path / get_model_spec("sface_2021dec").filename).write_bytes(b"sface-bytes")

    create_calls = 0

    def _probe(**_kwargs: object) -> tuple[_FakeDetector, _FakeRecognizer, int]:
        nonlocal create_calls
        create_calls += 1
        return _FakeDetector(), _FakeRecognizer(128), 128

    manager._create_and_probe = _probe  # type: ignore[method-assign]
    bundle1 = manager.ensure_loaded(require_checksum=False)
    bundle2 = manager.ensure_loaded(require_checksum=False)
    bundle3 = manager.ensure_loaded(require_checksum=False)

    assert bundle1 is bundle2 is bundle3
    assert create_calls == 1
    assert manager.get_health().healthy is True
    assert manager.get_health().degraded is False
    assert manager.get_health().embedding_dimension == 128
    assert manager.get_health().device_mode == "cpu"


def test_model_manager_gpu_fallback_to_cpu_and_dimension_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / get_model_spec("yunet_2026may").filename).write_bytes(b"yunet")
    (tmp_path / get_model_spec("sface_2021dec").filename).write_bytes(b"sface")

    monkeypatch.setattr(
        cv2,
        "cuda",
        SimpleNamespace(getCudaEnabledDeviceCount=lambda: 1),
        raising=False,
    )
    monkeypatch.setattr(
        cv2.dnn,
        "DNN_BACKEND_CUDA",
        5,
        raising=False,
    )
    monkeypatch.setattr(
        cv2.dnn,
        "DNN_TARGET_CUDA",
        6,
        raising=False,
    )

    attempts: list[int] = []

    def _probe_with_cuda_fail(*, backend_id: int, **_kwargs: object) -> tuple[object, object, int]:
        attempts.append(backend_id)
        if backend_id != 0:
            raise RuntimeError("CUDA engine init failed in test")
        return _FakeDetector(), _FakeRecognizer(128), 128

    cfg = Settings(_env_file=None, vision_models_dir=str(tmp_path), vision_use_gpu=True)
    mgr = VisionModelManager(cfg)
    mgr._create_and_probe = _probe_with_cuda_fail  # type: ignore[method-assign]
    bundle = mgr.ensure_loaded(require_checksum=False)
    assert attempts == [5, 0]
    assert bundle.device_mode == "gpu_fallback_cpu"
    assert bundle.backend_id == 0
    assert bundle.target_id == 0

    # Wrong inspected dimension from corrupt recognizer raises ModelVerificationError
    class _BadDimRec:
        def alignCrop(self, img: np.ndarray, row: np.ndarray) -> np.ndarray:  # noqa: N802
            return np.zeros((112, 112, 3), dtype=np.uint8)

        def feature(self, crop: np.ndarray) -> np.ndarray:
            return np.ones((1, 512), dtype=np.float32)

    monkeypatch.setattr(
        cv2.FaceDetectorYN,
        "create",
        lambda **_kw: _FakeDetector(),
    )
    monkeypatch.setattr(
        cv2.FaceRecognizerSF,
        "create",
        lambda **_kw: _BadDimRec(),
    )
    bad_mgr = VisionModelManager(Settings(_env_file=None, vision_models_dir=str(tmp_path)))
    with pytest.raises(ModelVerificationError) as dim_exc:
        bad_mgr.ensure_loaded(require_checksum=False)
    assert dim_exc.value.error_code == "vision_model_dimension_mismatch"
    assert bad_mgr.is_degraded is True


@pytest.mark.skipif(
    not _real_models_verified_on_disk(),
    reason="Verified OpenCV Zoo YuNet & SFace ONNX weights not present on disk",
)
def test_real_opencv_zoo_cpu_load_detect_align_and_embed() -> None:
    """Verify real downloaded MIT/Apache-2.0 OpenCV Zoo models load once and infer on CPU."""
    reset_vision_model_manager()
    cfg = Settings(
        _env_file=None,
        vision_models_dir=str(_REPO_MODELS_DIR),
        vision_require_model_checksum=True,
        vision_use_gpu=False,
    )
    mgr = VisionModelManager(cfg)
    bundle = mgr.ensure_loaded()
    assert mgr.ensure_loaded() is bundle
    assert bundle.device_mode == "cpu"
    assert bundle.inspected_embedding_dimension == 128
    assert bundle.detector_sha256 == get_model_spec("yunet_2026may").sha256
    assert bundle.recognizer_sha256 == get_model_spec("sface_2021dec").sha256

    # Real YuNet inference on blank textured frame -> COMPLETED_NO_FACES
    raw = _encode_image_bytes(_make_textured_rgb(320, 240), fmt="JPEG")
    pre = preprocess_image_bytes(raw, settings=cfg)
    det = detect_faces(pre, model_manager=mgr, settings=cfg)
    assert det.status == "COMPLETED_NO_FACES"
    assert det.faces == []
    assert det.detection_model == "yunet_2026may"

    # Real SFace alignCrop + feature inference produces valid 128-d L2 unit embedding
    synthetic_row = np.array(_make_face_row(90.0, 40.0, 120.0, 140.0, 0.99), dtype=np.float32)
    aligned = align_face(pre.bgr_image, face_row=synthetic_row, model_manager=mgr, settings=cfg)
    assert isinstance(aligned, AlignedFace)
    assert aligned.crop_bgr.shape == (112, 112, 3)

    emb = extract_face_embedding(aligned, model_manager=mgr, settings=cfg)
    assert emb.dimension == 128
    assert emb.model_family == "sface"
    assert emb.model_version == "2021dec"
    assert emb.model_checksum == bundle.recognizer_sha256
    assert abs(emb.l2_norm - 1.0) < 1e-4
    assert bool(np.all(np.isfinite(emb.vector)))


# ---------------------------------------------------------------------------
# B. Image Preprocessing, Safety Limits & Temp File Cleanup Tests
# ---------------------------------------------------------------------------


def test_preprocess_supports_jpeg_png_webp_grayscale_alpha_and_exif() -> None:
    rgb = _make_textured_rgb(120, 80)

    for fmt, expected_mime in [
        ("JPEG", "image/jpeg"),
        ("PNG", "image/png"),
        ("WEBP", "image/webp"),
    ]:
        payload = _encode_image_bytes(rgb, fmt=fmt)
        snapshot = bytes(payload)
        res = preprocess_image_bytes(payload)
        assert payload == snapshot  # Original bytes preserved unmutated
        assert res.mime_type == expected_mime
        assert res.original_width == 120
        assert res.original_height == 80
        assert res.bgr_image.shape == (80, 120, 3)
        assert res.bgr_image.dtype == np.uint8

    # Grayscale L mode
    gray_bytes = _encode_image_bytes(rgb, fmt="PNG", mode="L")
    gray_res = preprocess_image_bytes(gray_bytes)
    assert gray_res.original_mode == "L"
    assert gray_res.had_alpha is False
    assert gray_res.bgr_image.shape == (80, 120, 3)

    # RGBA transparency compositing onto neutral gray background
    rgba = np.zeros((64, 64, 4), dtype=np.uint8)
    rgba[:, :, 0] = 250  # R
    rgba[:, :, 3] = 0  # Fully transparent -> background neutral gray (128, 128, 128)
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG")
    alpha_res = preprocess_image_bytes(buf.getvalue())
    assert alpha_res.original_mode == "RGBA"
    assert alpha_res.had_alpha is True
    assert alpha_res.bgr_image.shape == (64, 64, 3)
    assert int(alpha_res.bgr_image[0, 0, 0]) == 128

    # Palette transparency ('P' mode with transparency)
    pal_bytes = _encode_image_bytes(rgb, fmt="PNG", mode="P")
    pal_res = preprocess_image_bytes(pal_bytes)
    assert pal_res.original_mode == "P"
    assert pal_res.had_alpha is True

    # EXIF orientation=6 swaps 120x80 landscape into 80x120 portrait
    exif_bytes = _encode_image_bytes(rgb, fmt="JPEG", exif_orientation=6)
    exif_res = preprocess_image_bytes(exif_bytes)
    assert exif_res.exif_orientation_applied is True
    assert exif_res.original_width == 80
    assert exif_res.original_height == 120
    assert exif_res.bgr_image.shape == (120, 80, 3)

    # Corrupt EXIF app1 payload must not break valid JPEG pixel decoding
    pil_bad_exif = Image.fromarray(rgb)
    bad_buf = io.BytesIO()
    pil_bad_exif.save(bad_buf, format="JPEG", exif=b"Exif\x00\x00CORRUPT_HEADER")
    corrupt_meta_res = preprocess_image_bytes(bad_buf.getvalue())
    assert corrupt_meta_res.exif_orientation_applied is False
    assert corrupt_meta_res.original_width == 120
    assert corrupt_meta_res.original_height == 80

    # LA grayscale+alpha and 16-bit grayscale normalization
    la_bytes = _encode_image_bytes(rgb, fmt="PNG", mode="LA")
    la_res = preprocess_image_bytes(la_bytes)
    assert la_res.original_mode == "LA"
    assert la_res.had_alpha is True

    i16_arr = np.arange(0, 64 * 64, dtype=np.uint16).reshape(64, 64) * 16
    i16_buf = io.BytesIO()
    Image.fromarray(i16_arr).save(i16_buf, format="PNG")
    i16_res = preprocess_image_bytes(i16_buf.getvalue())
    assert i16_res.original_mode == "I;16"
    assert i16_res.bgr_image.shape == (64, 64, 3)


def test_preprocess_resizes_oversized_resolution_and_computes_scales() -> None:
    rgb = _make_textured_rgb(800, 400)
    raw = _encode_image_bytes(rgb, fmt="PNG")
    cfg = PreprocessingConfig(max_processing_dimension=400, min_dimension=32)
    res = preprocess_image_bytes(raw, config=cfg)

    assert res.original_width == 800
    assert res.original_height == 400
    assert res.processed_width == 400
    assert res.processed_height == 200
    assert pytest.approx(res.scale_x, rel=1e-4) == 2.0
    assert pytest.approx(res.scale_y, rel=1e-4) == 2.0


def test_preprocess_rejects_corrupt_unsupported_bombs_small_and_huge_payloads() -> None:
    with pytest.raises(ImageDecodeError):
        preprocess_image_bytes(b"")

    with pytest.raises(ImageDecodeError):
        preprocess_image_bytes(b"\xff\xd8\xff\xe0corrupt-not-a-valid-jpeg-stream")

    # Unsupported format (BMP)
    bmp_buf = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(bmp_buf, format="BMP")
    with pytest.raises(ImageValidationError) as fmt_exc:
        preprocess_image_bytes(bmp_buf.getvalue())
    assert fmt_exc.value.error_code == "unsupported_image_format"

    # Too small image
    tiny_bytes = _encode_image_bytes(_make_textured_rgb(20, 20), fmt="PNG")
    with pytest.raises(ImageValidationError) as small_exc:
        preprocess_image_bytes(tiny_bytes, config=PreprocessingConfig(min_dimension=32))
    assert small_exc.value.error_code == "image_too_small"

    # Payload byte size limit
    normal_bytes = _encode_image_bytes(_make_textured_rgb(80, 80), fmt="PNG")
    with pytest.raises(ImageValidationError) as size_exc:
        preprocess_image_bytes(normal_bytes, config=PreprocessingConfig(max_file_bytes=64))
    assert size_exc.value.error_code == "image_too_large"

    # Header-patched decompression bomb (16-bit PNG IHDR claiming 50000x50000 pixels)
    small_png = bytearray(_encode_image_bytes(_make_textured_rgb(64, 64), fmt="PNG"))
    small_png[16:24] = struct.pack(">II", 50000, 50000)
    # Recompute IHDR CRC at bytes [29:33]
    import zlib

    ihdr_crc = zlib.crc32(bytes(small_png[12:29])) & 0xFFFFFFFF
    small_png[29:33] = struct.pack(">I", ihdr_crc)
    with pytest.raises(DecompressionBombError):
        preprocess_image_bytes(
            bytes(small_png),
            config=PreprocessingConfig(max_width=4000, max_height=4000, max_pixels=4_000_000),
        )


def test_managed_temp_dir_cleans_up_on_success_and_exception() -> None:
    created_paths: list[Path] = []
    with managed_temp_dir("test_ok_") as tmp_dir:
        created_paths.append(tmp_dir)
        sample = tmp_dir / "temp_frame.bin"
        sample.write_bytes(b"1234")
        assert sample.exists()
    assert not created_paths[0].exists()

    with pytest.raises(RuntimeError, match="boom"):
        with managed_temp_dir("test_err_") as tmp_dir:
            created_paths.append(tmp_dir)
            (tmp_dir / "leaked.bin").write_bytes(b"secret")
            raise RuntimeError("boom")
    assert not created_paths[1].exists()


# ---------------------------------------------------------------------------
# C. Multi-Face Detection, Deduplication, Quality & Alignment Tests
# ---------------------------------------------------------------------------


def test_detection_handles_zero_one_two_many_and_partial_failures(tmp_path: Path) -> None:
    rgb = _make_textured_rgb(600, 400)
    raw = _encode_image_bytes(rgb, fmt="PNG")
    pre = preprocess_image_bytes(raw)
    event_id = uuid.uuid4()
    photo_id = uuid.uuid4()

    # 1. Zero faces -> COMPLETED_NO_FACES
    zero_mgr = _make_stub_manager(tmp_path, detector=_FakeDetector(rows=None))
    zero_res = detect_faces(pre, event_id=event_id, photo_id=photo_id, model_manager=zero_mgr)
    assert isinstance(zero_res, DetectionResult)
    assert zero_res.status == "COMPLETED_NO_FACES"
    assert zero_res.usable_face_count == 0
    assert zero_res.faces == []

    # 1b. One face and two faces -> COMPLETED with exact count and distinct IDs
    one_row = np.array([_make_face_row(100, 80, 90, 110, score=0.96)], dtype=np.float32)
    one_res = detect_faces(
        pre,
        event_id=event_id,
        photo_id=photo_id,
        model_manager=_make_stub_manager(tmp_path, detector=_FakeDetector(rows=one_row)),
    )
    assert one_res.status == "COMPLETED"
    assert one_res.usable_face_count == 1

    two_rows = np.array(
        [
            _make_face_row(60, 80, 90, 110, score=0.96),
            _make_face_row(300, 90, 85, 105, score=0.91),
        ],
        dtype=np.float32,
    )
    two_res = detect_faces(
        pre,
        event_id=event_id,
        photo_id=photo_id,
        model_manager=_make_stub_manager(tmp_path, detector=_FakeDetector(rows=two_rows)),
    )
    assert two_res.status == "COMPLETED"
    assert two_res.usable_face_count == 2
    assert len({f.face_id for f in two_res.faces}) == 2

    # 2. Five faces -> all 5 distinct faces returned with distinct IDs
    five_rows = np.array(
        [
            _make_face_row(20 + i * 110, 80, 90, 110, score=0.95 - i * 0.02)
            for i in range(5)
        ],
        dtype=np.float32,
    )
    five_mgr = _make_stub_manager(tmp_path, detector=_FakeDetector(rows=five_rows))
    five_res = detect_faces(pre, event_id=event_id, photo_id=photo_id, model_manager=five_mgr)
    assert five_res.status == "COMPLETED"
    assert five_res.usable_face_count == 5
    assert five_res.rejected_face_count == 0
    assert len({f.face_id for f in five_res.faces}) == 5
    record = five_res.faces[0].to_record_dict()
    assert record["event_id"] == str(event_id)
    assert record["photo_id"] == str(photo_id)
    assert record["detection_model"] == "yunet_2026may"

    # 2b. max_faces_per_photo cap enforces deterministic top-confidence truncation
    capped_res = detect_faces(
        pre,
        event_id=event_id,
        photo_id=photo_id,
        model_manager=five_mgr,
        max_faces=3,
    )
    assert capped_res.status == "PARTIALLY_COMPLETED"
    assert capped_res.usable_face_count == 3
    cap_rejected = [
        r for r in capped_res.rejected_faces if r.reason == "max_faces_per_photo_exceeded"
    ]
    assert len(cap_rejected) == 2

    # 2c. Scaled coordinates map resized detections back to original pixel dimensions
    scaled_pre = preprocess_image_bytes(
        _encode_image_bytes(_make_textured_rgb(800, 400), fmt="PNG"),
        config=PreprocessingConfig(max_processing_dimension=400),
    )
    scaled_row = np.array([_make_face_row(50, 40, 60, 70, score=0.92)], dtype=np.float32)
    scaled_res = detect_faces(
        scaled_pre,
        model_manager=_make_stub_manager(tmp_path, detector=_FakeDetector(rows=scaled_row)),
    )
    assert scaled_res.status == "COMPLETED"
    assert pytest.approx(scaled_res.faces[0].bbox.x, rel=1e-4) == 100.0
    assert pytest.approx(scaled_res.faces[0].bbox.width, rel=1e-4) == 120.0

    # 3. Partial completion: 1 sharp valid face + 1 tiny face + 1 invalid negative box
    partial_rows = np.array(
        [
            _make_face_row(60, 60, 100, 120, score=0.93),
            _make_face_row(260, 100, 14, 16, score=0.88),  # Too small (< min_face_size=24)
            _make_face_row(-200, -200, 50, 50, score=0.85),  # Outside bounds
        ],
        dtype=np.float32,
    )
    part_mgr = _make_stub_manager(tmp_path, detector=_FakeDetector(rows=partial_rows))
    part_res = detect_faces(
        pre,
        event_id=event_id,
        photo_id=photo_id,
        model_manager=part_mgr,
        quality_config=QualityConfig(min_face_size=24),
    )
    assert part_res.status == "PARTIALLY_COMPLETED"
    assert part_res.usable_face_count == 1
    assert part_res.rejected_face_count == 2
    assert any("face_too_small" in r.reason for r in part_res.rejected_faces)
    assert any(r.reason == "bbox_outside_image_bounds" for r in part_res.rejected_faces)

    # 4. Detector inference crash -> raises FaceDetectionError (never marks photo completed)
    err_mgr = _make_stub_manager(
        tmp_path,
        detector=_FakeDetector(raise_exc=RuntimeError("inference segfault")),
    )
    with pytest.raises(FaceDetectionError):
        detect_faces(pre, model_manager=err_mgr)


def test_geometry_validation_deduplication_and_blur_partial_quality() -> None:
    # Raw row validation edge cases
    ok, _ = validate_raw_detection_row(
        np.array(_make_face_row(10, 10, 50, 50, 0.9), dtype=np.float32),
        img_width=320,
        img_height=240,
        min_score=0.6,
    )
    assert ok is True

    nan_row = np.array(_make_face_row(10, 10, 50, 50, 0.9), dtype=np.float32)
    nan_row[0] = np.nan
    assert validate_raw_detection_row(nan_row, img_width=320, img_height=240, min_score=0.6) == (
        False,
        "non_finite_detection_values",
    )

    assert validate_raw_detection_row(
        np.array(_make_face_row(10, 10, 0, 50, 0.9), dtype=np.float32),
        img_width=320,
        img_height=240,
        min_score=0.6,
    ) == (False, "non_positive_bbox_dimensions")

    assert validate_raw_detection_row(
        np.array(_make_face_row(10, 10, 800, 50, 0.9), dtype=np.float32),
        img_width=320,
        img_height=240,
        min_score=0.6,
    ) == (False, "impossible_oversized_bbox")

    # Duplicate overlapping box suppression keeps higher confidence box
    dup_rows = np.array(
        [
            _make_face_row(50, 50, 80, 90, score=0.72),
            _make_face_row(52, 51, 80, 90, score=0.94),
            _make_face_row(200, 50, 80, 90, score=0.81),
        ],
        dtype=np.float32,
    )
    deduped = deduplicate_detection_rows(dup_rows, iou_threshold=0.45)
    assert len(deduped) == 2
    assert pytest.approx(float(deduped[0, 14]), rel=1e-4) == 0.94
    assert pytest.approx(float(deduped[1, 14]), rel=1e-4) == 0.81

    # Blur & partial-bounds quality checks
    blurred_bgr = _make_textured_rgb(320, 240, blur=True)[:, :, ::-1].copy()
    row = _make_face_row(60, 50, 90, 100, 0.9)
    lm_tuple = tuple((row[i], row[i + 1]) for i in range(4, 14, 2))
    q_blur = assess_face_quality(
        blurred_bgr,
        proc_bbox_xywh=(60, 50, 90, 100),
        proc_landmarks_xy=lm_tuple,
        config=QualityConfig(min_blur_variance=20.0),
    )
    assert q_blur.passed is False
    assert "excessive_blur" in q_blur.rejection_reasons

    # Face mostly out of bounds (< 50% visible) rejected; >= 50% visible passes
    sharp_bgr = _make_textured_rgb(320, 240, blur=False)[:, :, ::-1].copy()
    q_edge = assess_face_quality(
        sharp_bgr,
        proc_bbox_xywh=(-80, 40, 100, 100),
        proc_landmarks_xy=((-50, 75), (-10, 75), (-30, 95), (-45, 118), (-15, 118)),
        config=QualityConfig(min_in_bounds_ratio=0.5),
    )
    assert q_edge.passed is False
    assert "out_of_bounds" in q_edge.rejection_reasons

    q_edge_ok = assess_face_quality(
        sharp_bgr,
        proc_bbox_xywh=(-30, 40, 100, 100),
        proc_landmarks_xy=((5, 75), (45, 75), (25, 95), (10, 118), (40, 118)),
        config=QualityConfig(min_in_bounds_ratio=0.5, min_blur_variance=15.0),
    )
    assert q_edge_ok.passed is True
    assert q_edge_ok.in_bounds_ratio >= 0.5


def test_alignment_and_embedding_validation_contracts(tmp_path: Path) -> None:
    bgr = _make_textured_rgb(240, 240)[:, :, ::-1].copy()
    valid_row = np.array(_make_face_row(50, 50, 100, 120, 0.95), dtype=np.float32)

    validated = validate_alignment_inputs(bgr, valid_row)
    assert validated.shape[0] == 15

    # Reject invalid image dtype
    with pytest.raises(FaceAlignmentError):
        validate_alignment_inputs(bgr.astype(np.float32), valid_row)

    # Reject collapsed eye landmarks
    collapsed_eyes = valid_row.copy()
    collapsed_eyes[6] = collapsed_eyes[4]
    collapsed_eyes[7] = collapsed_eyes[5]
    with pytest.raises(FaceAlignmentError, match="Eye landmarks"):
        validate_alignment_inputs(bgr, collapsed_eyes)

    # Reject collinear landmarks (eyes, nose, mouth all on same horizontal line)
    collinear = valid_row.copy()
    for idx in (5, 7, 9, 11, 13):
        collinear[idx] = 100.0
    collinear[10] = collinear[4] + 5.0
    collinear[12] = collinear[6] - 5.0
    with pytest.raises(FaceAlignmentError, match="collinear"):
        validate_alignment_inputs(bgr, collinear)

    # Embedding vector validation
    vec = validate_embedding_vector(np.ones(128, dtype=np.float64) * 3.0, expected_dimension=128)
    assert vec.dtype == np.float32
    assert pytest.approx(float(np.linalg.norm(vec)), rel=1e-5) == 1.0
    assert pytest.approx(cosine_similarity(vec, vec), rel=1e-5) == 1.0

    for bad_input, expected_code in [
        (None, "missing_embedding"),
        (np.array([True] * 128), "invalid_embedding_type"),
        (np.ones(64, dtype=np.float32), "embedding_dimension_mismatch"),
        (np.array([np.nan] + [1.0] * 127, dtype=np.float32), "non_finite_embedding"),
        (np.zeros(128, dtype=np.float32), "zero_embedding_vector"),
    ]:
        with pytest.raises(FaceEmbeddingError) as exc_info:
            validate_embedding_vector(bad_input, expected_dimension=128)
        assert exc_info.value.error_code == expected_code

    # End-to-end mocked alignment + embedding extraction + compatibility check
    mgr = _make_stub_manager(tmp_path, detector=_FakeDetector())
    aligned = align_face(bgr, face_row=valid_row, model_manager=mgr)
    emb = extract_face_embedding(aligned, model_manager=mgr)
    ok_compat, err_compat = check_embedding_compatibility(
        query_family=emb.model_family,
        query_version=emb.model_version,
        query_checksum=emb.model_checksum,
        query_dimension=emb.dimension,
        query_preprocessing=emb.preprocessing_version,
        index_family="sface",
        index_version="2021dec",
        index_checksum=emb.model_checksum,
        index_dimension=128,
        index_preprocessing="v1_bgr_exif_l2",
    )
    assert (ok_compat, err_compat) == (True, None)

    mismatch_ok, mismatch_reason = check_embedding_compatibility(
        query_family=emb.model_family,
        query_version=emb.model_version,
        query_checksum=emb.model_checksum,
        query_dimension=emb.dimension,
        query_preprocessing=emb.preprocessing_version,
        index_family="sface",
        index_version="2021dec",
        index_checksum="0" * 64,
        index_dimension=128,
        index_preprocessing="v1_bgr_exif_l2",
    )
    assert mismatch_ok is False
    assert mismatch_reason is not None

    # Invalid crop shape to extract_face_embedding raises FaceEmbeddingError
    with pytest.raises(FaceEmbeddingError) as bad_crop_exc:
        extract_face_embedding(
            AlignedFace(crop_bgr=np.zeros((64, 64, 3), dtype=np.uint8)),
            model_manager=mgr,
        )
    assert bad_crop_exc.value.error_code == "invalid_aligned_crop"

    # Runtime exception inside SFace.feature() marks error retryable
    class _BrokenRec(_FakeRecognizer):
        def feature(self, crop: np.ndarray) -> np.ndarray:
            raise RuntimeError("transient DNN execution error")

    broken_mgr = _make_stub_manager(tmp_path, detector=_FakeDetector(), recognizer=_BrokenRec())
    with pytest.raises(FaceEmbeddingError) as feat_err:
        extract_face_embedding(aligned, model_manager=broken_mgr)
    assert feat_err.value.retryable is True
