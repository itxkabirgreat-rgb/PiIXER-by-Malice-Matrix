"""Image validation, EXIF safety, SHA-256 hashing, and WebP thumbnail generation."""

from __future__ import annotations

import hashlib
import io
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath, PureWindowsPath

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings
from app.core.exceptions import ValidationAppError

ALLOWED_EXTENSIONS: dict[str, str] = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}

FORMAT_TO_MIME: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}

FORMAT_TO_EXT: dict[str, str] = {
    "JPEG": "jpg",
    "PNG": "png",
    "WEBP": "webp",
}

ALLOWED_CONTENT_TYPES = frozenset(
    {
        "image/jpeg",
        "image/jpg",
        "image/pjpeg",
        "image/png",
        "image/webp",
    }
)


@dataclass(slots=True)
class ValidatedImageResult:
    sanitized_filename: str
    file_hash: str
    file_size: int
    mime_type: str
    storage_ext: str
    width: int
    height: int
    capture_timestamp: datetime | None
    oriented_thumbnail_bytes: bytes


def sanitize_original_filename(filename: str | None) -> str:
    """Extract safe basename for display only (never used for filesystem paths)."""
    raw = (filename or "").strip()
    if not raw:
        raise ValidationAppError("Filename is required", error_code="invalid_filename")

    # Strip both POSIX and Windows directory components
    base = PureWindowsPath(PurePosixPath(raw).name).name
    base = re.sub(r"[\x00-\x1f\x7f]+", "", base).strip()
    if not base or base in {".", ".."}:
        raise ValidationAppError("Filename is invalid", error_code="invalid_filename")
    if len(base) > 255:
        stem, ext = os.path.splitext(base)
        base = stem[: 255 - len(ext)] + ext
    return base


def _parse_exif_capture_timestamp(img: Image.Image) -> datetime | None:
    try:
        exif = img.getexif()
        if not exif:
            return None
        raw_dt = exif.get(36867) or exif.get(306)
        if not isinstance(raw_dt, str):
            return None
        parsed = datetime.strptime(raw_dt.strip(), "%Y:%m:%d %H:%M:%S")
        return parsed.replace(tzinfo=UTC)
    except Exception:
        return None


def generate_webp_thumbnail(img: Image.Image, *, max_size: int) -> bytes:
    """Create an EXIF-oriented, optimized WebP thumbnail without altering the original bytes."""
    try:
        oriented = ImageOps.exif_transpose(img)
    except Exception:
        oriented = img

    if oriented.mode not in {"RGB", "RGBA"}:
        has_alpha = "A" in oriented.getbands()
        oriented = oriented.convert("RGBA" if has_alpha else "RGB")

    thumb = oriented.copy()
    thumb.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    thumb.save(out, format="WEBP", quality=82, method=4)
    return out.getvalue()


def validate_and_prepare_image(
    raw_bytes: bytes,
    *,
    filename: str | None,
    content_type: str | None,
    settings: Settings,
) -> ValidatedImageResult:
    """Validate image bytes, size, MIME, extension, decompression limits, and build thumbnail."""
    safe_name = sanitize_original_filename(filename)

    if len(raw_bytes) == 0:
        raise ValidationAppError("Uploaded file is empty", error_code="empty_file")

    if len(raw_bytes) > settings.max_upload_file_bytes:
        raise ValidationAppError(
            f"File exceeds maximum size of {settings.max_upload_file_bytes} bytes",
            error_code="file_too_large",
            status_code=413,
        )

    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationAppError(
            f"Unsupported file extension '{ext or '(none)'}'. Supported: .jpg, .jpeg, .png, .webp",
            error_code="unsupported_extension",
        )

    cleaned_ct = (content_type or "").split(";")[0].strip().lower()
    if (
        cleaned_ct
        and cleaned_ct != "application/octet-stream"
        and cleaned_ct not in ALLOWED_CONTENT_TYPES
    ):
        raise ValidationAppError(
            f"Unsupported Content-Type '{cleaned_ct}'",
            error_code="invalid_mime_type",
        )

    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    prev_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
    try:
        # Phase A: verify bitstream integrity and header dimensions
        try:
            with Image.open(io.BytesIO(raw_bytes)) as probe:
                detected_format = (probe.format or "").upper()
                width, height = probe.size
                if detected_format not in FORMAT_TO_MIME:
                    raise ValidationAppError(
                        "Unsupported or unrecognized image format",
                        error_code="unsupported_image_format",
                    )
                if width <= 0 or height <= 0:
                    raise ValidationAppError(
                        "Image has invalid zero dimensions",
                        error_code="invalid_dimensions",
                    )
                if (
                    width > settings.max_image_dimension
                    or height > settings.max_image_dimension
                    or (width * height) > settings.max_image_pixels
                ):
                    raise ValidationAppError(
                        f"Image dimensions ({width}x{height}) exceed safety limits",
                        error_code="excessive_dimensions",
                    )
                probe.verify()
        except ValidationAppError:
            raise
        except Image.DecompressionBombError as exc:
            raise ValidationAppError(
                "Image exceeds decompression bomb pixel limits",
                error_code="excessive_dimensions",
            ) from exc
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
            raise ValidationAppError(
                "Corrupted or invalid image file",
                error_code="corrupted_image",
            ) from exc

        expected_format = ALLOWED_EXTENSIONS[ext]
        if detected_format != expected_format:
            raise ValidationAppError(
                f"File contents ({detected_format}) do not match file extension '{ext}'",
                error_code="extension_content_mismatch",
            )

        # Phase B: full pixel decode + EXIF inspection + thumbnail rendering
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img.load()
                capture_ts = _parse_exif_capture_timestamp(img)
                try:
                    oriented = ImageOps.exif_transpose(img)
                    final_w, final_h = oriented.size
                except Exception:
                    final_w, final_h = img.size
                thumb_bytes = generate_webp_thumbnail(img, max_size=settings.thumbnail_max_size)
        except ValidationAppError:
            raise
        except Image.DecompressionBombError as exc:
            raise ValidationAppError(
                "Image exceeds decompression bomb pixel limits",
                error_code="excessive_dimensions",
            ) from exc
        except Exception as exc:
            raise ValidationAppError(
                f"Failed to decode image or generate thumbnail ({exc.__class__.__name__})",
                error_code="thumbnail_or_decode_failed",
            ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max_pixels

    return ValidatedImageResult(
        sanitized_filename=safe_name,
        file_hash=file_hash,
        file_size=len(raw_bytes),
        mime_type=FORMAT_TO_MIME[detected_format],
        storage_ext=FORMAT_TO_EXT[detected_format],
        width=final_w,
        height=final_h,
        capture_timestamp=capture_ts,
        oriented_thumbnail_bytes=thumb_bytes,
    )
