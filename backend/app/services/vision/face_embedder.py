"""SFace embedding generation, numeric/norm validation, and model compatibility checks."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from app.core.config import Settings, get_settings
from app.services.vision.exceptions import FaceEmbeddingError
from app.services.vision.face_aligner import ALIGNED_FACE_SIZE, AlignedFace
from app.services.vision.model_loader import VisionModelManager, get_vision_model_manager


@dataclass(slots=True)
class FaceEmbeddingResult:
    """L2-normalized face embedding stamped with exact model provenance metadata."""

    vector: np.ndarray
    dimension: int
    dtype: str
    l2_norm: float
    model_family: str
    model_version: str
    model_checksum: str
    preprocessing_version: str
    normalization: str = "l2"

    def to_list(self) -> list[float]:
        return [float(x) for x in self.vector.tolist()]


def validate_embedding_vector(
    raw_vector: np.ndarray | Sequence[float] | None,
    *,
    expected_dimension: int = 128,
    min_norm: float = 1e-6,
) -> np.ndarray:
    """Validate embedding presence, numeric dtype, dimension, finiteness, and normalize L2."""
    if raw_vector is None:
        raise FaceEmbeddingError(
            "Embedding vector is missing",
            error_code="missing_embedding",
        )

    try:
        arr = np.asarray(raw_vector)
    except Exception as exc:
        raise FaceEmbeddingError(
            f"Embedding vector could not be converted to numeric array ({exc.__class__.__name__})",
            error_code="invalid_embedding_type",
        ) from exc

    if arr.dtype == np.bool_ or not np.issubdtype(arr.dtype, np.number):
        raise FaceEmbeddingError(
            f"Embedding must have numeric dtype, got {arr.dtype}",
            error_code="invalid_embedding_type",
        )

    flat = arr.reshape(-1).astype(np.float32, copy=False)
    if flat.shape != (expected_dimension,):
        raise FaceEmbeddingError(
            f"Embedding dimension mismatch: expected {expected_dimension}, got {flat.shape[0]}",
            error_code="embedding_dimension_mismatch",
            details={"expected": expected_dimension, "actual": int(flat.shape[0])},
        )

    if not bool(np.all(np.isfinite(flat))):
        raise FaceEmbeddingError(
            "Embedding vector contains NaN or Inf values",
            error_code="non_finite_embedding",
        )

    norm = float(np.linalg.norm(flat))
    if not math.isfinite(norm) or norm <= min_norm:
        raise FaceEmbeddingError(
            "Embedding vector has zero or degenerate L2 norm",
            error_code="zero_embedding_vector",
        )

    normalized = np.ascontiguousarray(flat / norm, dtype=np.float32)
    return normalized


def extract_face_embedding(
    aligned_face: AlignedFace,
    *,
    model_manager: VisionModelManager | None = None,
    settings: Settings | None = None,
) -> FaceEmbeddingResult:
    """Extract and validate an L2-normalized SFace embedding from a 112x112 aligned BGR crop."""
    if aligned_face is None or not isinstance(aligned_face.crop_bgr, np.ndarray):
        raise FaceEmbeddingError("Aligned face crop is required", error_code="invalid_aligned_crop")
    crop = aligned_face.crop_bgr
    if crop.shape != (ALIGNED_FACE_SIZE, ALIGNED_FACE_SIZE, 3) or crop.dtype != np.uint8:
        raise FaceEmbeddingError(
            f"Aligned crop must be uint8 (112, 112, 3), got shape={crop.shape} dtype={crop.dtype}",
            error_code="invalid_aligned_crop",
        )

    cfg = settings or get_settings()
    manager = model_manager or get_vision_model_manager(cfg)
    bundle = manager.ensure_loaded()

    try:
        with bundle.recognizer_lock:
            raw_feat = bundle.recognizer.feature(crop)
    except Exception as exc:
        raise FaceEmbeddingError(
            f"SFace feature extraction failed ({exc.__class__.__name__})",
            retryable=True,
        ) from exc

    expected_dim = bundle.inspected_embedding_dimension
    normalized = validate_embedding_vector(raw_feat, expected_dimension=expected_dim)
    final_norm = float(np.linalg.norm(normalized))

    return FaceEmbeddingResult(
        vector=normalized,
        dimension=expected_dim,
        dtype="float32",
        l2_norm=final_norm,
        model_family=bundle.recognizer_spec.family,
        model_version=bundle.recognizer_spec.version,
        model_checksum=bundle.recognizer_sha256,
        preprocessing_version=bundle.recognizer_spec.preprocessing_version,
        normalization="l2",
    )


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Compute bounded cosine similarity in [-1.0, 1.0] between two validated equal-dim vectors."""
    if vec_a.shape != vec_b.shape or vec_a.ndim != 1:
        raise FaceEmbeddingError(
            f"Incompatible embedding shapes for similarity: {vec_a.shape} vs {vec_b.shape}",
            error_code="embedding_dimension_mismatch",
        )
    a = validate_embedding_vector(vec_a, expected_dimension=int(vec_a.shape[0]))
    b = validate_embedding_vector(vec_b, expected_dimension=int(vec_b.shape[0]))
    score = float(np.dot(a, b))
    return max(-1.0, min(1.0, score))


def check_embedding_compatibility(
    *,
    query_family: str,
    query_version: str,
    query_checksum: str,
    query_dimension: int,
    query_preprocessing: str,
    index_family: str,
    index_version: str,
    index_checksum: str,
    index_dimension: int,
    index_preprocessing: str,
) -> tuple[bool, str | None]:
    """Ensure query and indexed face embeddings originate from compatible models/preprocessing."""
    if query_family != index_family:
        return False, f"Model family mismatch ({query_family} vs {index_family})"
    if query_version != index_version:
        return False, f"Model version mismatch ({query_version} vs {index_version})"
    if query_checksum != index_checksum:
        return False, "Model checksum mismatch between query and indexed embeddings"
    if query_dimension != index_dimension:
        return False, f"Embedding dimension mismatch ({query_dimension} vs {index_dimension})"
    if query_preprocessing != index_preprocessing:
        return False, (
            f"Preprocessing version mismatch ({query_preprocessing} vs {index_preprocessing})"
        )
    return True, None
