"""Consistent 5-point landmark validation and SFace similarity-warp face alignment."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from app.core.config import Settings, get_settings
from app.services.vision.exceptions import FaceAlignmentError
from app.services.vision.model_loader import VisionModelManager, get_vision_model_manager

ALIGNED_FACE_SIZE = 112


@dataclass(slots=True)
class AlignedFace:
    """112x112 BGR aligned face crop ready for SFace embedding extraction."""

    crop_bgr: np.ndarray
    width: int = ALIGNED_FACE_SIZE
    height: int = ALIGNED_FACE_SIZE
    alignment_method: str = "sface_5point_similarity"
    preprocessing_version: str = "v1_bgr_exif_l2"


def validate_alignment_inputs(
    bgr_image: np.ndarray,
    face_row: np.ndarray,
) -> np.ndarray:
    """Validate BGR image array, bounding box, and 5 landmarks prior to alignment."""
    if bgr_image is None or not isinstance(bgr_image, np.ndarray):
        raise FaceAlignmentError("Input image must be a valid NumPy BGR array")
    if bgr_image.ndim != 3 or bgr_image.shape[2] != 3 or bgr_image.dtype != np.uint8:
        raise FaceAlignmentError(
            f"Expected uint8 (H, W, 3) BGR image, got shape={bgr_image.shape} "
            f"dtype={bgr_image.dtype}"
        )
    img_h, img_w = int(bgr_image.shape[0]), int(bgr_image.shape[1])
    if img_h < 16 or img_w < 16:
        raise FaceAlignmentError(f"Image too small for face alignment ({img_w}x{img_h})")

    row = np.asarray(face_row, dtype=np.float32).reshape(-1)
    if row.shape[0] < 14:
        raise FaceAlignmentError(
            f"Expected at least 14 detection values for 5-point alignment, got {row.shape[0]}"
        )
    if not bool(np.all(np.isfinite(row[:14]))):
        raise FaceAlignmentError("Face row contains NaN or Inf coordinates")

    x, y, w, h = float(row[0]), float(row[1]), float(row[2]), float(row[3])
    if w <= 0.0 or h <= 0.0:
        raise FaceAlignmentError("Bounding box dimensions must be positive for alignment")
    if x + w <= 0.0 or y + h <= 0.0 or x >= img_w or y >= img_h:
        raise FaceAlignmentError("Bounding box does not intersect source image bounds")

    # Validate 5 landmarks (right_eye, left_eye, nose, right_mouth, left_mouth)
    pts = [(float(row[i]), float(row[i + 1])) for i in range(4, 14, 2)]
    for lx, ly in pts:
        if lx < -0.5 * img_w or lx > 1.5 * img_w or ly < -0.5 * img_h or ly > 1.5 * img_h:
            raise FaceAlignmentError("Facial landmarks fall excessively outside image bounds")

    eye_dist = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    if eye_dist < 1.0:
        raise FaceAlignmentError("Eye landmarks are degenerate/collapsed for similarity alignment")

    mouth_dist = math.hypot(pts[4][0] - pts[3][0], pts[4][1] - pts[3][1])
    if mouth_dist < 0.5:
        raise FaceAlignmentError(
            "Mouth landmarks are degenerate/collapsed for similarity alignment"
        )

    # Ensure the 5 landmarks span 2D space (reject collinear eye/nose/mouth configurations
    # while allowing symmetric frontal faces where eye-mid, nose, and mouth-mid share x)
    rx, ry = pts[0]
    lx, ly = pts[1]
    nose_x, nose_y = pts[2]
    mouth_mid_x = (pts[3][0] + pts[4][0]) * 0.5
    mouth_mid_y = (pts[3][1] + pts[4][1]) * 0.5
    twice_area_eyes_mouth = abs((lx - rx) * (mouth_mid_y - ry) - (ly - ry) * (mouth_mid_x - rx))
    twice_area_eyes_nose = abs((lx - rx) * (nose_y - ry) - (ly - ry) * (nose_x - rx))
    if max(twice_area_eyes_mouth, twice_area_eyes_nose) < 1.0:
        raise FaceAlignmentError("Facial landmarks are nearly collinear; alignment rejected")

    return np.ascontiguousarray(row, dtype=np.float32)


def align_face(
    bgr_image: np.ndarray,
    *,
    face_row: np.ndarray,
    model_manager: VisionModelManager | None = None,
    settings: Settings | None = None,
) -> AlignedFace:
    """Align a detected face into a 112x112 BGR crop via SFace's 5-point similarity transform."""
    validated_row = validate_alignment_inputs(bgr_image, face_row)
    cfg = settings or get_settings()
    manager = model_manager or get_vision_model_manager(cfg)
    bundle = manager.ensure_loaded()

    try:
        with bundle.recognizer_lock:
            aligned = bundle.recognizer.alignCrop(bgr_image, validated_row)
    except Exception as exc:
        raise FaceAlignmentError(
            f"Face alignment transform failed ({exc.__class__.__name__})"
        ) from exc

    if aligned is None or not isinstance(aligned, np.ndarray):
        raise FaceAlignmentError("alignCrop returned empty output")
    if aligned.shape != (ALIGNED_FACE_SIZE, ALIGNED_FACE_SIZE, 3) or aligned.dtype != np.uint8:
        raise FaceAlignmentError(
            f"Unexpected aligned face crop shape={aligned.shape} dtype={aligned.dtype}"
        )

    return AlignedFace(
        crop_bgr=np.ascontiguousarray(aligned),
        width=ALIGNED_FACE_SIZE,
        height=ALIGNED_FACE_SIZE,
        alignment_method="sface_5point_similarity",
        preprocessing_version=bundle.recognizer_spec.preprocessing_version,
    )
