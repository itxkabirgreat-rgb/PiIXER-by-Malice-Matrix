"""Conservative face readability and quality checks (no demographic/biometric profiling)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.core.config import Settings, get_settings


@dataclass(frozen=True, slots=True)
class QualityConfig:
    """Thresholds controlling conservative face crop & landmark readability checks."""

    min_face_size: int = 24
    min_eye_distance: float = 6.0
    min_blur_variance: float = 15.0
    min_in_bounds_ratio: float = 0.5
    min_brightness: float = 8.0
    max_brightness: float = 248.0
    min_contrast_std: float = 5.0

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> QualityConfig:
        cfg = settings or get_settings()
        return cls(
            min_face_size=cfg.vision_min_face_size,
            min_blur_variance=cfg.vision_min_blur_variance,
            min_in_bounds_ratio=cfg.vision_min_face_in_bounds_ratio,
        )


@dataclass(slots=True)
class FaceQualityResult:
    """Readability metadata and explicit rejection reasons for one detected face."""

    passed: bool
    face_width: float
    face_height: float
    min_dimension: float
    in_bounds_ratio: float
    eye_distance_px: float
    landmarks_valid: bool
    blur_score: float
    brightness_mean: float
    contrast_std: float
    rejection_reasons: list[str] = field(default_factory=list)
    note: str = "Signal readability metrics only; does not guarantee identity accuracy."

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "face_width": round(self.face_width, 2),
            "face_height": round(self.face_height, 2),
            "min_dimension": round(self.min_dimension, 2),
            "in_bounds_ratio": round(self.in_bounds_ratio, 4),
            "eye_distance_px": round(self.eye_distance_px, 2),
            "landmarks_valid": self.landmarks_valid,
            "blur_score": round(self.blur_score, 3),
            "brightness_mean": round(self.brightness_mean, 2),
            "contrast_std": round(self.contrast_std, 2),
            "rejection_reasons": list(self.rejection_reasons),
            "note": self.note,
        }


def _validate_landmarks(
    landmarks_xy: tuple[tuple[float, float], ...],
    *,
    bbox_x: float,
    bbox_y: float,
    bbox_w: float,
    bbox_h: float,
    img_w: int,
    img_h: int,
    min_eye_distance: float,
) -> tuple[bool, float]:
    if len(landmarks_xy) != 5:
        return False, 0.0
    for lx, ly in landmarks_xy:
        if not (math.isfinite(lx) and math.isfinite(ly)):
            return False, 0.0
        # Allow minor margin around box for angled/boundary faces, reject gross outliers
        pad_x = max(bbox_w * 0.35, 16.0)
        pad_y = max(bbox_h * 0.35, 16.0)
        if (
            lx < bbox_x - pad_x
            or lx > bbox_x + bbox_w + pad_x
            or ly < bbox_y - pad_y
            or ly > bbox_y + bbox_h + pad_y
        ):
            return False, 0.0
        if lx < -0.25 * img_w or lx > 1.25 * img_w or ly < -0.25 * img_h or ly > 1.25 * img_h:
            return False, 0.0

    rx, ry = landmarks_xy[0]
    lx, ly = landmarks_xy[1]
    eye_dist = math.hypot(lx - rx, ly - ry)
    if not math.isfinite(eye_dist) or eye_dist < min_eye_distance:
        return False, eye_dist

    return True, eye_dist


def assess_face_quality(
    bgr_image: np.ndarray,
    *,
    proc_bbox_xywh: tuple[float, float, float, float],
    proc_landmarks_xy: tuple[tuple[float, float], ...],
    orig_scale_x: float = 1.0,
    orig_scale_y: float = 1.0,
    config: QualityConfig | None = None,
    settings: Settings | None = None,
) -> FaceQualityResult:
    """Evaluate conservative readability checks on a candidate face crop."""
    cfg = config or QualityConfig.from_settings(settings)
    if bgr_image.ndim != 3 or bgr_image.shape[2] != 3:
        return FaceQualityResult(
            passed=False,
            face_width=0.0,
            face_height=0.0,
            min_dimension=0.0,
            in_bounds_ratio=0.0,
            eye_distance_px=0.0,
            landmarks_valid=False,
            blur_score=0.0,
            brightness_mean=0.0,
            contrast_std=0.0,
            rejection_reasons=["invalid_image_array"],
        )

    img_h, img_w = int(bgr_image.shape[0]), int(bgr_image.shape[1])
    bx, by, bw, bh = proc_bbox_xywh
    orig_w = bw * orig_scale_x
    orig_h = bh * orig_scale_y
    min_dim = min(orig_w, orig_h)
    reasons: list[str] = []

    if not all(math.isfinite(v) for v in (bx, by, bw, bh)) or bw <= 0 or bh <= 0:
        return FaceQualityResult(
            passed=False,
            face_width=0.0,
            face_height=0.0,
            min_dimension=0.0,
            in_bounds_ratio=0.0,
            eye_distance_px=0.0,
            landmarks_valid=False,
            blur_score=0.0,
            brightness_mean=0.0,
            contrast_std=0.0,
            rejection_reasons=["invalid_bbox_geometry"],
        )

    if min_dim < cfg.min_face_size:
        reasons.append("face_too_small")

    x1 = max(0, int(math.floor(bx)))
    y1 = max(0, int(math.floor(by)))
    x2 = min(img_w, int(math.ceil(bx + bw)))
    y2 = min(img_h, int(math.ceil(by + bh)))

    raw_area = bw * bh
    ix1 = max(0.0, bx)
    iy1 = max(0.0, by)
    ix2 = min(float(img_w), bx + bw)
    iy2 = min(float(img_h), by + bh)
    inter_area = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    in_bounds_ratio = inter_area / raw_area if raw_area > 0 else 0.0
    if in_bounds_ratio < cfg.min_in_bounds_ratio:
        reasons.append("out_of_bounds")

    min_eye_proc = cfg.min_eye_distance / max(orig_scale_x, orig_scale_y, 1.0)
    landmarks_ok, eye_dist_proc = _validate_landmarks(
        proc_landmarks_xy,
        bbox_x=bx,
        bbox_y=by,
        bbox_w=bw,
        bbox_h=bh,
        img_w=img_w,
        img_h=img_h,
        min_eye_distance=min_eye_proc,
    )
    eye_dist_orig = eye_dist_proc * ((orig_scale_x + orig_scale_y) / 2.0)
    if not landmarks_ok:
        reasons.append("invalid_landmarks")

    blur_score = 0.0
    brightness = 0.0
    contrast = 0.0
    if x2 - x1 >= 4 and y2 - y1 >= 4:
        crop = bgr_image[y1:y2, x1:x2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        contrast = float(gray.std())

        if blur_score < cfg.min_blur_variance:
            reasons.append("excessive_blur")
        if brightness < cfg.min_brightness or brightness > cfg.max_brightness:
            reasons.append("extreme_exposure")
        if contrast < cfg.min_contrast_std:
            reasons.append("low_contrast")
    else:
        reasons.append("empty_crop")

    return FaceQualityResult(
        passed=len(reasons) == 0,
        face_width=orig_w,
        face_height=orig_h,
        min_dimension=min_dim,
        in_bounds_ratio=in_bounds_ratio,
        eye_distance_px=eye_dist_orig,
        landmarks_valid=landmarks_ok,
        blur_score=blur_score,
        brightness_mean=brightness,
        contrast_std=contrast,
        rejection_reasons=reasons,
    )
