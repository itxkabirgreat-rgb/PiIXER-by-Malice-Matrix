"""Authoritative registry of local OpenCV Zoo models, checksums, licenses, and specs."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.services.vision.exceptions import ModelVerificationError

OPENCV_ZOO_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
OPENCV_ZOO_REPO = "https://github.com/opencv/opencv_zoo"


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Immutable model specification pinning provenance, license, checksum, and I/O contract."""

    model_key: str
    role: Literal["detector", "recognizer"]
    family: str
    version: str
    source_repo: str
    source_commit: str
    source_path: str
    filename: str
    sha256: str
    expected_size_bytes: int
    license_name: str
    license_file: str
    attribution: str
    training_dataset_notice: str
    input_requirements: str
    output_dimension: int
    preprocessing_version: str
    normalization: str


REGISTERED_MODELS: dict[str, ModelSpec] = {
    "yunet_2026may": ModelSpec(
        model_key="yunet_2026may",
        role="detector",
        family="yunet",
        version="2026may",
        source_repo=OPENCV_ZOO_REPO,
        source_commit=OPENCV_ZOO_COMMIT,
        source_path="models/face_detection_yunet/face_detection_yunet_2026may.onnx",
        filename="face_detection_yunet_2026may.onnx",
        sha256="ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
        expected_size_bytes=229738,
        license_name="MIT",
        license_file="face_detection_yunet.LICENSE.txt",
        attribution="Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>; OpenCV Zoo contributors",
        training_dataset_notice=(
            "Model weights released under MIT License; trained on WIDER FACE (check WIDER FACE "
            "terms for dataset usage; local inference weights carry MIT terms)."
        ),
        input_requirements="BGR uint8 image with dynamic (width, height) via setInputSize",
        output_dimension=15,
        preprocessing_version="v1_bgr_exif_l2",
        normalization="none",
    ),
    "yunet_2023mar": ModelSpec(
        model_key="yunet_2023mar",
        role="detector",
        family="yunet",
        version="2023mar",
        source_repo=OPENCV_ZOO_REPO,
        source_commit=OPENCV_ZOO_COMMIT,
        source_path="models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        filename="face_detection_yunet_2023mar.onnx",
        sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        expected_size_bytes=232589,
        license_name="MIT",
        license_file="face_detection_yunet.LICENSE.txt",
        attribution="Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>; OpenCV Zoo contributors",
        training_dataset_notice=(
            "Model weights released under MIT License; static-shape export suitable for OpenCV 4.x "
            "(2026may dynamic-shape export is preferred for OpenCV 5.x)."
        ),
        input_requirements="BGR uint8 image resized or matched to setInputSize",
        output_dimension=15,
        preprocessing_version="v1_bgr_exif_l2",
        normalization="none",
    ),
    "sface_2021dec": ModelSpec(
        model_key="sface_2021dec",
        role="recognizer",
        family="sface",
        version="2021dec",
        source_repo=OPENCV_ZOO_REPO,
        source_commit=OPENCV_ZOO_COMMIT,
        source_path="models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        filename="face_recognition_sface_2021dec.onnx",
        sha256="0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
        expected_size_bytes=38696353,
        license_name="Apache-2.0",
        license_file="face_recognition_sface.LICENSE.txt",
        attribution=(
            "SFace contributed by Yaoyao Zhong (Apache-2.0); ONNX conversion by Chengrui Wang; "
            "OpenCV Zoo contributors"
        ),
        training_dataset_notice=(
            "Model weights and OpenCV Zoo directory distributed under Apache License 2.0."
        ),
        input_requirements="112x112 BGR uint8 aligned face crop from FaceRecognizerSF.alignCrop",
        output_dimension=128,
        preprocessing_version="v1_bgr_exif_l2",
        normalization="l2",
    ),
}


def get_model_spec(model_key: str) -> ModelSpec:
    """Return pinned ModelSpec or raise ModelVerificationError if unknown."""
    spec = REGISTERED_MODELS.get(model_key)
    if spec is None:
        raise ModelVerificationError(
            f"Unregistered vision model key: {model_key}",
            error_code="unknown_vision_model",
            details={"model_key": model_key, "supported": sorted(REGISTERED_MODELS)},
        )
    return spec


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest streaming in 1 MiB chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_model_file(
    spec: ModelSpec,
    models_dir: Path,
    *,
    require_checksum: bool = True,
) -> tuple[Path, str]:
    """Verify model file exists, is non-empty, and matches pinned SHA-256 checksum."""
    model_path = (models_dir / spec.filename).resolve(strict=False)
    if not model_path.exists() or not model_path.is_file():
        raise ModelVerificationError(
            f"Vision model file not found: {spec.filename}",
            error_code="vision_model_missing",
            details={"model_key": spec.model_key, "expected_path": str(model_path)},
        )

    size_bytes = model_path.stat().st_size
    if size_bytes <= 0:
        raise ModelVerificationError(
            f"Vision model file is empty: {spec.filename}",
            error_code="vision_model_corrupt",
            details={"model_key": spec.model_key, "path": str(model_path)},
        )

    actual_sha256 = compute_file_sha256(model_path)
    if require_checksum:
        if actual_sha256 != spec.sha256.lower():
            raise ModelVerificationError(
                f"Checksum mismatch for model {spec.filename}",
                error_code="vision_model_checksum_mismatch",
                details={
                    "model_key": spec.model_key,
                    "expected_sha256": spec.sha256,
                    "actual_sha256": actual_sha256,
                },
            )
        if size_bytes != spec.expected_size_bytes:
            raise ModelVerificationError(
                f"Unexpected file size for model {spec.filename}",
                error_code="vision_model_size_mismatch",
                details={
                    "model_key": spec.model_key,
                    "expected_size_bytes": spec.expected_size_bytes,
                    "actual_size_bytes": size_bytes,
                },
            )

    return model_path, actual_sha256


def list_registered_models() -> list[ModelSpec]:
    """Return all registered vision model specs."""
    return list(REGISTERED_MODELS.values())
