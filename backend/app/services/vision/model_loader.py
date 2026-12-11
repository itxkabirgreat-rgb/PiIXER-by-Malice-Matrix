"""Process-scoped model loader with checksum verification, CPU/GPU handling, and health tracking."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.core.config import Settings, get_settings
from app.core.logging import get_logger, log_event
from app.services.vision.exceptions import ModelUnavailableError, ModelVerificationError
from app.services.vision.model_registry import (
    ModelSpec,
    get_model_spec,
    verify_model_file,
)

logger = get_logger(__name__)


@dataclass(slots=True)
class WorkerVisionHealth:
    """Health snapshot reported by the process-local vision model manager."""

    healthy: bool
    degraded: bool
    reason: str | None
    detector_loaded: bool
    recognizer_loaded: bool
    device_mode: str
    detector_model_key: str | None
    recognizer_model_key: str | None
    detector_version: str | None
    recognizer_version: str | None
    detector_checksum: str | None
    recognizer_checksum: str | None
    embedding_dimension: int | None
    load_attempts: int
    last_loaded_at: datetime | None


@dataclass(slots=True)
class LoadedModelBundle:
    """Process-singleton loaded YuNet detector and SFace recognizer with inference locks."""

    detector: Any
    recognizer: Any
    detector_spec: ModelSpec
    recognizer_spec: ModelSpec
    detector_path: Path
    recognizer_path: Path
    detector_sha256: str
    recognizer_sha256: str
    inspected_embedding_dimension: int
    backend_id: int
    target_id: int
    device_mode: str
    score_threshold: float
    nms_threshold: float
    top_k: int
    loaded_at: datetime
    detector_lock: threading.Lock = field(default_factory=threading.Lock)
    recognizer_lock: threading.Lock = field(default_factory=threading.Lock)


def _select_backend_and_target(use_gpu: bool) -> tuple[int, int, str]:
    """Resolve OpenCV DNN backend/target with CPU default and safe GPU->CPU fallback."""
    default_backend = 0
    default_target = 0
    if not use_gpu:
        return default_backend, default_target, "cpu"

    try:
        cuda_mod = getattr(cv2, "cuda", None)
        if cuda_mod is not None and cuda_mod.getCudaEnabledDeviceCount() > 0:
            cuda_backend = getattr(cv2.dnn, "DNN_BACKEND_CUDA", default_backend)
            cuda_target = getattr(cv2.dnn, "DNN_TARGET_CUDA", default_target)
            return cuda_backend, cuda_target, "cuda"
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "CUDA probe failed; falling back to CPU inference",
            error=exc.__class__.__name__,
        )

    return default_backend, default_target, "gpu_fallback_cpu"


class VisionModelManager:
    """Singleton process manager loading YuNet & SFace once per worker process."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._lock = threading.Lock()
        self._bundle: LoadedModelBundle | None = None
        self._degraded: bool = False
        self._degraded_reason: str | None = None
        self._load_attempts: int = 0

    @property
    def is_loaded(self) -> bool:
        return self._bundle is not None

    @property
    def is_degraded(self) -> bool:
        return self._degraded

    def get_health(self) -> WorkerVisionHealth:
        bundle = self._bundle
        if bundle is not None and not self._degraded:
            return WorkerVisionHealth(
                healthy=True,
                degraded=False,
                reason=None,
                detector_loaded=True,
                recognizer_loaded=True,
                device_mode=bundle.device_mode,
                detector_model_key=bundle.detector_spec.model_key,
                recognizer_model_key=bundle.recognizer_spec.model_key,
                detector_version=bundle.detector_spec.version,
                recognizer_version=bundle.recognizer_spec.version,
                detector_checksum=bundle.detector_sha256,
                recognizer_checksum=bundle.recognizer_sha256,
                embedding_dimension=bundle.inspected_embedding_dimension,
                load_attempts=self._load_attempts,
                last_loaded_at=bundle.loaded_at,
            )

        return WorkerVisionHealth(
            healthy=False,
            degraded=self._degraded,
            reason=self._degraded_reason or "Models not yet loaded",
            detector_loaded=False,
            recognizer_loaded=False,
            device_mode="cpu",
            detector_model_key=self._settings.vision_detector_model,
            recognizer_model_key=self._settings.vision_recognizer_model,
            detector_version=None,
            recognizer_version=None,
            detector_checksum=None,
            recognizer_checksum=None,
            embedding_dimension=None,
            load_attempts=self._load_attempts,
            last_loaded_at=None,
        )

    def ensure_loaded(
        self,
        *,
        models_dir: Path | None = None,
        detector_key: str | None = None,
        recognizer_key: str | None = None,
        use_gpu: bool | None = None,
        require_checksum: bool | None = None,
    ) -> LoadedModelBundle:
        """Load YuNet & SFace once per process, marking worker degraded if loading fails."""
        if self._bundle is not None and not self._degraded:
            return self._bundle

        with self._lock:
            if self._bundle is not None and not self._degraded:
                return self._bundle

            self._load_attempts += 1
            cfg = self._settings
            target_dir = (models_dir or cfg.vision_models_root).resolve(strict=False)
            det_key = detector_key or cfg.vision_detector_model
            rec_key = recognizer_key or cfg.vision_recognizer_model
            want_gpu = cfg.vision_use_gpu if use_gpu is None else use_gpu
            check_sha = (
                cfg.vision_require_model_checksum
                if require_checksum is None
                else require_checksum
            )

            try:
                det_spec = get_model_spec(det_key)
                rec_spec = get_model_spec(rec_key)
                if det_spec.role != "detector":
                    raise ModelVerificationError(
                        f"Model '{det_key}' is not a face detector",
                        error_code="invalid_detector_role",
                    )
                if rec_spec.role != "recognizer":
                    raise ModelVerificationError(
                        f"Model '{rec_key}' is not a face recognizer",
                        error_code="invalid_recognizer_role",
                    )

                det_path, det_sha = verify_model_file(
                    det_spec, target_dir, require_checksum=check_sha
                )
                rec_path, rec_sha = verify_model_file(
                    rec_spec, target_dir, require_checksum=check_sha
                )

                backend_id, target_id, device_mode = _select_backend_and_target(want_gpu)
                detector, recognizer, inspected_dim, actual_mode = self._instantiate_models(
                    det_path=det_path,
                    rec_path=rec_path,
                    det_spec=det_spec,
                    rec_spec=rec_spec,
                    backend_id=backend_id,
                    target_id=target_id,
                    device_mode=device_mode,
                    cfg=cfg,
                )

                bundle = LoadedModelBundle(
                    detector=detector,
                    recognizer=recognizer,
                    detector_spec=det_spec,
                    recognizer_spec=rec_spec,
                    detector_path=det_path,
                    recognizer_path=rec_path,
                    detector_sha256=det_sha,
                    recognizer_sha256=rec_sha,
                    inspected_embedding_dimension=inspected_dim,
                    backend_id=backend_id if actual_mode == device_mode else 0,
                    target_id=target_id if actual_mode == device_mode else 0,
                    device_mode=actual_mode,
                    score_threshold=cfg.vision_detector_score_threshold,
                    nms_threshold=cfg.vision_detector_nms_threshold,
                    top_k=cfg.vision_detector_top_k,
                    loaded_at=datetime.now(UTC),
                )
                self._bundle = bundle
                self._degraded = False
                self._degraded_reason = None

                log_event(
                    logger,
                    logging.INFO,
                    "Vision models loaded into worker process",
                    detector_model=det_spec.model_key,
                    detector_sha256=det_sha,
                    recognizer_model=rec_spec.model_key,
                    recognizer_sha256=rec_sha,
                    embedding_dimension=inspected_dim,
                    device_mode=actual_mode,
                )
                return bundle

            except ModelVerificationError as exc:
                self._bundle = None
                self._degraded = True
                self._degraded_reason = exc.message
                log_event(
                    logger,
                    logging.ERROR,
                    "Vision model verification failed; worker marked degraded",
                    error_code=exc.error_code,
                    reason=exc.message,
                )
                raise
            except Exception as exc:
                self._bundle = None
                self._degraded = True
                self._degraded_reason = f"{exc.__class__.__name__}: {exc}"
                log_event(
                    logger,
                    logging.ERROR,
                    "Vision model load failure; worker marked degraded",
                    exception_type=exc.__class__.__name__,
                    reason=str(exc),
                )
                raise ModelUnavailableError(
                    f"Failed to initialize local vision models: {exc.__class__.__name__}",
                    error_code="vision_model_load_failed",
                    details={"reason": str(exc)},
                ) from exc

    def _instantiate_models(
        self,
        *,
        det_path: Path,
        rec_path: Path,
        det_spec: ModelSpec,
        rec_spec: ModelSpec,
        backend_id: int,
        target_id: int,
        device_mode: str,
        cfg: Settings,
    ) -> tuple[Any, Any, int, str]:
        """Create OpenCV FaceDetectorYN and FaceRecognizerSF instances with CPU fallback."""
        try:
            detector, recognizer, inspected_dim = self._create_and_probe(
                det_path=det_path,
                rec_path=rec_path,
                rec_spec=rec_spec,
                backend_id=backend_id,
                target_id=target_id,
                cfg=cfg,
            )
            return detector, recognizer, inspected_dim, device_mode
        except Exception as exc:
            if device_mode == "cuda":
                log_event(
                    logger,
                    logging.WARNING,
                    "GPU vision inference initialization failed; falling back to CPU",
                    error=exc.__class__.__name__,
                )
                detector, recognizer, inspected_dim = self._create_and_probe(
                    det_path=det_path,
                    rec_path=rec_path,
                    rec_spec=rec_spec,
                    backend_id=0,
                    target_id=0,
                    cfg=cfg,
                )
                return detector, recognizer, inspected_dim, "gpu_fallback_cpu"
            raise

    def _create_and_probe(
        self,
        *,
        det_path: Path,
        rec_path: Path,
        rec_spec: ModelSpec,
        backend_id: int,
        target_id: int,
        cfg: Settings,
    ) -> tuple[Any, Any, int]:
        detector = cv2.FaceDetectorYN.create(
            model=str(det_path),
            config="",
            input_size=(320, 320),
            score_threshold=cfg.vision_detector_score_threshold,
            nms_threshold=cfg.vision_detector_nms_threshold,
            top_k=cfg.vision_detector_top_k,
            backend_id=backend_id,
            target_id=target_id,
        )
        recognizer = cv2.FaceRecognizerSF.create(
            model=str(rec_path),
            config="",
            backend_id=backend_id,
            target_id=target_id,
        )

        # Smoke probe both models and inspect actual output embedding dimension
        probe_det = np.zeros((320, 320, 3), dtype=np.uint8)
        detector.setInputSize((320, 320))
        detector.detect(probe_det)

        probe_crop = np.zeros((112, 112, 3), dtype=np.uint8)
        probe_feat = recognizer.feature(probe_crop)
        if probe_feat is None or probe_feat.size == 0:
            raise ModelVerificationError(
                "SFace smoke probe returned empty feature vector",
                error_code="vision_model_corrupt",
            )
        actual_dim = int(probe_feat.reshape(-1).shape[0])
        if actual_dim != rec_spec.output_dimension:
            raise ModelVerificationError(
                f"SFace model output dimension {actual_dim} does not match expected "
                f"{rec_spec.output_dimension}",
                error_code="vision_model_dimension_mismatch",
                details={"expected": rec_spec.output_dimension, "actual": actual_dim},
            )
        return detector, recognizer, actual_dim


_MANAGER_LOCK = threading.Lock()
_DEFAULT_MANAGER: VisionModelManager | None = None


def get_vision_model_manager(settings: Settings | None = None) -> VisionModelManager:
    """Return process-level VisionModelManager singleton."""
    global _DEFAULT_MANAGER
    if _DEFAULT_MANAGER is not None and settings is None:
        return _DEFAULT_MANAGER
    with _MANAGER_LOCK:
        if settings is not None:
            _DEFAULT_MANAGER = VisionModelManager(settings)
        elif _DEFAULT_MANAGER is None:
            _DEFAULT_MANAGER = VisionModelManager(get_settings())
        return _DEFAULT_MANAGER


def reset_vision_model_manager() -> None:
    """Reset process singleton (intended for deterministic unit/integration tests)."""
    global _DEFAULT_MANAGER
    with _MANAGER_LOCK:
        _DEFAULT_MANAGER = None
