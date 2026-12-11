"""Multi-face YuNet detection with geometry validation, IoU dedup, and partial-failure support."""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import numpy as np

from app.core.config import Settings, get_settings
from app.core.logging import get_logger, log_event
from app.services.vision.exceptions import FaceDetectionError, ModelUnavailableError
from app.services.vision.image_preprocessor import PreprocessedImage
from app.services.vision.model_loader import VisionModelManager, get_vision_model_manager
from app.services.vision.quality_checker import (
    FaceQualityResult,
    QualityConfig,
    assess_face_quality,
)

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BoundingBox:
    """Normalized face bounding box in original oriented pixel coordinates."""

    x: float
    y: float
    width: float
    height: float

    @property
    def x2(self) -> float:
        return self.x + self.width

    @property
    def y2(self) -> float:
        return self.y + self.height

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    def to_dict(self) -> dict[str, float]:
        return {
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "width": round(self.width, 3),
            "height": round(self.height, 3),
        }


@dataclass(frozen=True, slots=True)
class FaceLandmarks:
    """5-point YuNet landmarks: right eye, left eye, nose tip, right mouth, left mouth."""

    right_eye: tuple[float, float]
    left_eye: tuple[float, float]
    nose_tip: tuple[float, float]
    right_mouth: tuple[float, float]
    left_mouth: tuple[float, float]

    def as_tuple(self) -> tuple[tuple[float, float], ...]:
        return (
            self.right_eye,
            self.left_eye,
            self.nose_tip,
            self.right_mouth,
            self.left_mouth,
        )

    def to_dict(self) -> dict[str, list[float]]:
        return {
            "right_eye": [round(self.right_eye[0], 3), round(self.right_eye[1], 3)],
            "left_eye": [round(self.left_eye[0], 3), round(self.left_eye[1], 3)],
            "nose_tip": [round(self.nose_tip[0], 3), round(self.nose_tip[1], 3)],
            "right_mouth": [round(self.right_mouth[0], 3), round(self.right_mouth[1], 3)],
            "left_mouth": [round(self.left_mouth[0], 3), round(self.left_mouth[1], 3)],
        }


@dataclass(slots=True)
class DetectedFace:
    """Structured individual face record prepared for alignment, embedding, and DB persistence."""

    face_id: uuid.UUID
    event_id: uuid.UUID | None
    photo_id: uuid.UUID | None
    bbox: BoundingBox
    landmarks: FaceLandmarks
    score: float
    raw_processed_row: np.ndarray
    quality: FaceQualityResult
    detection_model: str
    detection_model_version: str
    detected_at: datetime

    def to_record_dict(self) -> dict[str, object]:
        return {
            "face_id": str(self.face_id),
            "event_id": str(self.event_id) if self.event_id else None,
            "photo_id": str(self.photo_id) if self.photo_id else None,
            "bbox": self.bbox.to_dict(),
            "landmarks": self.landmarks.to_dict(),
            "detection_score": round(self.score, 6),
            "quality_metadata": self.quality.to_dict(),
            "detection_model": self.detection_model,
            "detection_model_version": self.detection_model_version,
            "detected_at": self.detected_at.isoformat(),
        }


@dataclass(slots=True)
class RejectedFace:
    """Candidate face detection rejected due to invalid geometry, quality, or alignment failure."""

    bbox: BoundingBox | None
    score: float | None
    reason: str
    quality: FaceQualityResult | None = None


@dataclass(slots=True)
class DetectionResult:
    """Outcome of running YuNet multi-face detection + geometry/quality checks on one photo."""

    status: Literal["COMPLETED", "COMPLETED_NO_FACES", "PARTIALLY_COMPLETED"]
    faces: list[DetectedFace] = field(default_factory=list)
    rejected_faces: list[RejectedFace] = field(default_factory=list)
    raw_detection_count: int = 0
    usable_face_count: int = 0
    rejected_face_count: int = 0
    processed_width: int = 0
    processed_height: int = 0
    original_width: int = 0
    original_height: int = 0
    detection_model: str = ""
    detection_model_version: str = ""


def _compute_iou(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
) -> float:
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    inter_x1 = max(ax, bx)
    inter_y1 = max(ay, by)
    inter_x2 = min(ax + aw, bx + bw)
    inter_y2 = min(ay + ah, by + bh)
    inter_w = max(0.0, inter_x2 - inter_x1)
    inter_h = max(0.0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h
    if inter_area <= 0.0:
        return 0.0
    union_area = (aw * ah) + (bw * bh) - inter_area
    return inter_area / union_area if union_area > 0 else 0.0


def validate_raw_detection_row(
    row: np.ndarray,
    *,
    img_width: int,
    img_height: int,
    min_score: float,
) -> tuple[bool, str | None]:
    """Validate raw YuNet 15-float row geometry and confidence before downstream use."""
    if row is None or row.ndim != 1 or row.shape[0] < 15:
        return False, "malformed_detection_row"
    if not bool(np.all(np.isfinite(row[:15]))):
        return False, "non_finite_detection_values"

    x, y, w, h = float(row[0]), float(row[1]), float(row[2]), float(row[3])
    score = float(row[14])

    if score < min_score or score > 1.0001:
        return False, "low_detection_score"
    if w <= 0.0 or h <= 0.0:
        return False, "non_positive_bbox_dimensions"
    if w > img_width * 1.5 or h > img_height * 1.5:
        return False, "impossible_oversized_bbox"
    if x + w <= 0.0 or y + h <= 0.0 or x >= img_width or y >= img_height:
        return False, "bbox_outside_image_bounds"

    return True, None


def deduplicate_detection_rows(
    rows: np.ndarray,
    *,
    iou_threshold: float = 0.45,
) -> np.ndarray:
    """Suppress overlapping duplicate detections deterministically sorted by score descending."""
    if rows is None or len(rows) == 0:
        return np.empty((0, 15), dtype=np.float32)

    order = np.argsort(-rows[:, 14], kind="mergesort")
    kept_indices: list[int] = []
    for idx in order:
        cand = rows[idx]
        cand_box = (float(cand[0]), float(cand[1]), float(cand[2]), float(cand[3]))
        duplicate = False
        for k_idx in kept_indices:
            kept = rows[k_idx]
            kept_box = (float(kept[0]), float(kept[1]), float(kept[2]), float(kept[3]))
            if _compute_iou(cand_box, kept_box) >= iou_threshold:
                duplicate = True
                break
        if not duplicate:
            kept_indices.append(int(idx))

    return np.asarray(rows[kept_indices], dtype=np.float32)


def _scale_bbox_to_original(
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    scale_x: float,
    scale_y: float,
    orig_w: int,
    orig_h: int,
) -> BoundingBox:
    sx = max(0.0, min(float(orig_w), x * scale_x))
    sy = max(0.0, min(float(orig_h), y * scale_y))
    sx2 = max(sx, min(float(orig_w), (x + w) * scale_x))
    sy2 = max(sy, min(float(orig_h), (y + h) * scale_y))
    return BoundingBox(x=sx, y=sy, width=sx2 - sx, height=sy2 - sy)


def _scale_landmarks_to_original(
    row: np.ndarray,
    *,
    scale_x: float,
    scale_y: float,
) -> FaceLandmarks:
    return FaceLandmarks(
        right_eye=(float(row[4]) * scale_x, float(row[5]) * scale_y),
        left_eye=(float(row[6]) * scale_x, float(row[7]) * scale_y),
        nose_tip=(float(row[8]) * scale_x, float(row[9]) * scale_y),
        right_mouth=(float(row[10]) * scale_x, float(row[11]) * scale_y),
        left_mouth=(float(row[12]) * scale_x, float(row[13]) * scale_y),
    )


def detect_faces(
    preprocessed: PreprocessedImage,
    *,
    event_id: uuid.UUID | None = None,
    photo_id: uuid.UUID | None = None,
    model_manager: VisionModelManager | None = None,
    quality_config: QualityConfig | None = None,
    settings: Settings | None = None,
    score_threshold: float | None = None,
    max_faces: int | None = None,
    iou_dedup_threshold: float = 0.45,
) -> DetectionResult:
    """Detect all visible faces in a preprocessed BGR image using loaded YuNet singleton."""
    cfg = settings or get_settings()
    manager = model_manager or get_vision_model_manager(cfg)
    bundle = manager.ensure_loaded()

    min_score = cfg.vision_detector_score_threshold if score_threshold is None else score_threshold
    face_cap = cfg.vision_max_faces_per_photo if max_faces is None else max_faces
    q_cfg = quality_config or QualityConfig.from_settings(cfg)

    proc_w = preprocessed.processed_width
    proc_h = preprocessed.processed_height
    if preprocessed.bgr_image.shape[1] != proc_w or preprocessed.bgr_image.shape[0] != proc_h:
        raise FaceDetectionError(
            "Preprocessed image dimensions do not match metadata",
            retryable=False,
        )

    try:
        with bundle.detector_lock:
            bundle.detector.setInputSize((proc_w, proc_h))
            _retval, raw_faces = bundle.detector.detect(preprocessed.bgr_image)
    except ModelUnavailableError:
        raise
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "YuNet inference raised exception",
            event_id=str(event_id) if event_id else None,
            photo_id=str(photo_id) if photo_id else None,
            error=exc.__class__.__name__,
        )
        raise FaceDetectionError(
            f"Face detector inference failed ({exc.__class__.__name__})",
            retryable=True,
        ) from exc

    if raw_faces is None or len(raw_faces) == 0:
        return DetectionResult(
            status="COMPLETED_NO_FACES",
            faces=[],
            rejected_faces=[],
            raw_detection_count=0,
            usable_face_count=0,
            rejected_face_count=0,
            processed_width=proc_w,
            processed_height=proc_h,
            original_width=preprocessed.original_width,
            original_height=preprocessed.original_height,
            detection_model=bundle.detector_spec.model_key,
            detection_model_version=bundle.detector_spec.version,
        )

    raw_arr = np.asarray(raw_faces, dtype=np.float32)
    if raw_arr.ndim != 2 or raw_arr.shape[1] < 15:
        raise FaceDetectionError(
            f"Unexpected YuNet detection output shape: {raw_arr.shape}",
            retryable=False,
        )

    rejected: list[RejectedFace] = []
    valid_rows: list[np.ndarray] = []
    for row in raw_arr:
        ok, err_reason = validate_raw_detection_row(
            row, img_width=proc_w, img_height=proc_h, min_score=min_score
        )
        if not ok:
            score_val = (
                float(row[14])
                if row.shape[0] >= 15 and math.isfinite(float(row[14]))
                else None
            )
            rejected.append(
                RejectedFace(
                    bbox=None,
                    score=score_val,
                    reason=err_reason or "invalid_detection_geometry",
                )
            )
            continue
        valid_rows.append(row[:15])

    deduped = (
        deduplicate_detection_rows(np.vstack(valid_rows), iou_threshold=iou_dedup_threshold)
        if valid_rows
        else np.empty((0, 15), dtype=np.float32)
    )

    if len(deduped) > face_cap:
        for dropped in deduped[face_cap:]:
            rejected.append(
                RejectedFace(
                    bbox=_scale_bbox_to_original(
                        float(dropped[0]),
                        float(dropped[1]),
                        float(dropped[2]),
                        float(dropped[3]),
                        scale_x=preprocessed.scale_x,
                        scale_y=preprocessed.scale_y,
                        orig_w=preprocessed.original_width,
                        orig_h=preprocessed.original_height,
                    ),
                    score=float(dropped[14]),
                    reason="max_faces_per_photo_exceeded",
                )
            )
        deduped = deduped[:face_cap]

    detected_at = datetime.now(UTC)
    usable_faces: list[DetectedFace] = []
    for row in deduped:
        bx, by, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        score = float(row[14])
        proc_landmarks = (
            (float(row[4]), float(row[5])),
            (float(row[6]), float(row[7])),
            (float(row[8]), float(row[9])),
            (float(row[10]), float(row[11])),
            (float(row[12]), float(row[13])),
        )
        quality = assess_face_quality(
            preprocessed.bgr_image,
            proc_bbox_xywh=(bx, by, bw, bh),
            proc_landmarks_xy=proc_landmarks,
            orig_scale_x=preprocessed.scale_x,
            orig_scale_y=preprocessed.scale_y,
            config=q_cfg,
            settings=cfg,
        )
        orig_bbox = _scale_bbox_to_original(
            bx,
            by,
            bw,
            bh,
            scale_x=preprocessed.scale_x,
            scale_y=preprocessed.scale_y,
            orig_w=preprocessed.original_width,
            orig_h=preprocessed.original_height,
        )
        if not quality.passed:
            rejected.append(
                RejectedFace(
                    bbox=orig_bbox,
                    score=score,
                    reason=",".join(quality.rejection_reasons) or "quality_rejected",
                    quality=quality,
                )
            )
            continue

        orig_landmarks = _scale_landmarks_to_original(
            row, scale_x=preprocessed.scale_x, scale_y=preprocessed.scale_y
        )
        usable_faces.append(
            DetectedFace(
                face_id=uuid.uuid4(),
                event_id=event_id,
                photo_id=photo_id,
                bbox=orig_bbox,
                landmarks=orig_landmarks,
                score=min(1.0, max(0.0, score)),
                raw_processed_row=np.array(row, dtype=np.float32, copy=True),
                quality=quality,
                detection_model=bundle.detector_spec.model_key,
                detection_model_version=bundle.detector_spec.version,
                detected_at=detected_at,
            )
        )

    if len(usable_faces) == 0:
        status: Literal["COMPLETED", "COMPLETED_NO_FACES", "PARTIALLY_COMPLETED"] = (
            "COMPLETED_NO_FACES"
        )
    elif len(rejected) > 0:
        status = "PARTIALLY_COMPLETED"
    else:
        status = "COMPLETED"

    return DetectionResult(
        status=status,
        faces=usable_faces,
        rejected_faces=rejected,
        raw_detection_count=int(raw_arr.shape[0]),
        usable_face_count=len(usable_faces),
        rejected_face_count=len(rejected),
        processed_width=proc_w,
        processed_height=proc_h,
        original_width=preprocessed.original_width,
        original_height=preprocessed.original_height,
        detection_model=bundle.detector_spec.model_key,
        detection_model_version=bundle.detector_spec.version,
    )
