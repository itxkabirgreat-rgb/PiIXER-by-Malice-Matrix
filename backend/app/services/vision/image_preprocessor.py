"""Safe image decoding, EXIF orientation, color normalization, resizing, and temp cleanup."""

from __future__ import annotations

import hashlib
import io
import logging
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger, log_event
from app.services.vision.exceptions import (
    DecompressionBombError,
    ImageDecodeError,
    ImageValidationError,
)

logger = get_logger(__name__)

SUPPORTED_VISION_FORMATS: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


@dataclass(frozen=True, slots=True)
class PreprocessingConfig:
    """Configurable image decoding, safety limits, and resize bounds."""

    max_file_bytes: int = 26_214_400
    max_width: int = 16_000
    max_height: int = 16_000
    max_pixels: int = 80_000_000
    min_dimension: int = 32
    max_processing_dimension: int = 2048

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> PreprocessingConfig:
        cfg = settings or get_settings()
        return cls(
            max_file_bytes=cfg.max_upload_file_bytes,
            max_width=cfg.max_image_dimension,
            max_height=cfg.max_image_dimension,
            max_pixels=cfg.max_image_pixels,
            min_dimension=cfg.vision_min_image_dimension,
            max_processing_dimension=cfg.vision_max_processing_dimension,
        )


@dataclass(slots=True)
class PreprocessedImage:
    """Decoded BGR image ready for face detection alongside coordinate scale metadata."""

    bgr_image: np.ndarray
    original_width: int
    original_height: int
    processed_width: int
    processed_height: int
    scale_x: float
    scale_y: float
    mime_type: str
    sha256: str
    exif_orientation_applied: bool
    original_mode: str
    had_alpha: bool


@contextmanager
def managed_temp_dir(prefix: str = "grabpic_vision_") -> Iterator[Path]:
    """Create a temporary workspace directory and guarantee recursive cleanup on exit."""
    temp_dir = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield temp_dir
    finally:
        cleanup_errors: list[str] = []

        def _on_error(_fn, path: str, exc_info: object) -> None:
            cleanup_errors.append(f"{path}: {exc_info}")

        if temp_dir.exists():
            shutil.rmtree(temp_dir, onexc=_on_error)
        if cleanup_errors:
            log_event(
                logger,
                logging.WARNING,
                "Temporary vision directory cleanup encountered errors",
                temp_dir=str(temp_dir),
                error_count=len(cleanup_errors),
            )


def _normalize_pil_to_rgb(img: Image.Image) -> tuple[Image.Image, str, bool]:
    """Normalize grayscale, palette, CMYK, and alpha-channel images safely to RGB."""
    original_mode = img.mode
    has_alpha = "A" in img.getbands() or (
        img.mode == "P" and "transparency" in img.info
    )

    if img.mode == "RGB":
        return img, original_mode, False

    if has_alpha:
        rgba = img.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (128, 128, 128, 255))
        composited = Image.alpha_composite(background, rgba).convert("RGB")
        return composited, original_mode, True

    if img.mode.startswith("I;16"):
        # Normalize 16-bit grayscale cleanly down to 8-bit before RGB conversion
        arr = np.asarray(img, dtype=np.float32)
        max_val = float(arr.max()) if arr.size else 0.0
        scaled = (arr / max_val * 255.0) if max_val > 255.0 else arr
        u8 = np.clip(scaled, 0, 255).astype(np.uint8)
        return Image.fromarray(u8, mode="L").convert("RGB"), original_mode, False

    return img.convert("RGB"), original_mode, False


def preprocess_image_bytes(
    raw_bytes: bytes,
    *,
    config: PreprocessingConfig | None = None,
    settings: Settings | None = None,
) -> PreprocessedImage:
    """Safely decode image bytes, apply EXIF orientation, normalize BGR, and resize if oversized.

    Original `raw_bytes` are never mutated or recompressed.
    """
    cfg = config or PreprocessingConfig.from_settings(settings)

    if not raw_bytes:
        raise ImageDecodeError("Image payload is empty", error_code="empty_image")

    if len(raw_bytes) > cfg.max_file_bytes:
        raise ImageValidationError(
            f"Image payload exceeds max size of {cfg.max_file_bytes} bytes",
            error_code="image_too_large",
            status_code=413,
            details={"size_bytes": len(raw_bytes), "max_bytes": cfg.max_file_bytes},
        )

    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    prev_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = cfg.max_pixels

    try:
        # Step 1: verify format, header bounds, and bitstream without decompressing full pixels
        try:
            with Image.open(io.BytesIO(raw_bytes)) as probe:
                fmt = (probe.format or "").upper()
                if fmt not in SUPPORTED_VISION_FORMATS:
                    raise ImageValidationError(
                        f"Unsupported image format '{fmt or 'unknown'}'",
                        error_code="unsupported_image_format",
                    )
                hdr_w, hdr_h = probe.size
                if hdr_w <= 0 or hdr_h <= 0:
                    raise ImageValidationError(
                        "Image has invalid non-positive dimensions",
                        error_code="invalid_dimensions",
                    )
                if (
                    hdr_w > cfg.max_width
                    or hdr_h > cfg.max_height
                    or (hdr_w * hdr_h) > cfg.max_pixels
                ):
                    raise DecompressionBombError(
                        f"Image dimensions ({hdr_w}x{hdr_h}) exceed safety limits",
                        details={"width": hdr_w, "height": hdr_h},
                    )
                probe.verify()
        except (ImageValidationError, ImageDecodeError):
            raise
        except Image.DecompressionBombError as exc:
            raise DecompressionBombError(
                "Image exceeds Pillow decompression bomb pixel limit"
            ) from exc
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
            raise ImageDecodeError(
                f"Corrupted or unreadable image bitstream ({exc.__class__.__name__})"
            ) from exc

        # Step 2: full pixel decode, EXIF transpose, RGB->BGR normalization, and safe resize
        try:
            with Image.open(io.BytesIO(raw_bytes)) as decoded:
                decoded.load()

                exif_applied = False
                try:
                    raw_exif = decoded.getexif()
                    orientation_tag = raw_exif.get(274) if raw_exif else None
                    if orientation_tag and orientation_tag != 1:
                        exif_applied = True
                    oriented = ImageOps.exif_transpose(decoded)
                except Exception:
                    oriented = decoded
                    exif_applied = False

                orig_w, orig_h = oriented.size
                if orig_w < cfg.min_dimension or orig_h < cfg.min_dimension:
                    raise ImageValidationError(
                        f"Image dimensions ({orig_w}x{orig_h}) are below minimum "
                        f"{cfg.min_dimension}px",
                        error_code="image_too_small",
                        details={"width": orig_w, "height": orig_h},
                    )
                if (
                    orig_w > cfg.max_width
                    or orig_h > cfg.max_height
                    or (orig_w * orig_h) > cfg.max_pixels
                ):
                    raise DecompressionBombError(
                        f"Oriented image dimensions ({orig_w}x{orig_h}) exceed safety limits"
                    )

                rgb_img, original_mode, had_alpha = _normalize_pil_to_rgb(oriented)

                max_edge = max(orig_w, orig_h)
                if max_edge > cfg.max_processing_dimension:
                    ratio = cfg.max_processing_dimension / float(max_edge)
                    proc_w = max(1, int(round(orig_w * ratio)))
                    proc_h = max(1, int(round(orig_h * ratio)))
                    rgb_img = rgb_img.resize((proc_w, proc_h), Image.Resampling.LANCZOS)
                else:
                    proc_w, proc_h = orig_w, orig_h

                rgb_arr = np.asarray(rgb_img, dtype=np.uint8)
                if rgb_arr.ndim != 3 or rgb_arr.shape[2] != 3:
                    raise ImageDecodeError(
                        f"Unexpected normalized pixel array shape: {rgb_arr.shape}"
                    )
                # Convert RGB -> BGR contiguous uint8 for OpenCV YuNet/SFace
                bgr_arr = np.ascontiguousarray(rgb_arr[:, :, ::-1])
        except (ImageValidationError, ImageDecodeError):
            raise
        except Image.DecompressionBombError as exc:
            raise DecompressionBombError(
                "Image exceeds decompression bomb limits during pixel decode"
            ) from exc
        except MemoryError as exc:
            raise ImageValidationError(
                "Image exhausted processing memory limits",
                error_code="image_memory_limit",
                status_code=422,
            ) from exc
        except Exception as exc:
            raise ImageDecodeError(
                f"Failed to decode and preprocess image ({exc.__class__.__name__})"
            ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max_pixels

    return PreprocessedImage(
        bgr_image=bgr_arr,
        original_width=orig_w,
        original_height=orig_h,
        processed_width=proc_w,
        processed_height=proc_h,
        scale_x=orig_w / float(proc_w),
        scale_y=orig_h / float(proc_h),
        mime_type=SUPPORTED_VISION_FORMATS[fmt],
        sha256=sha256,
        exif_orientation_applied=exif_applied,
        original_mode=original_mode,
        had_alpha=had_alpha,
    )
