# GRABPIC Phase 2 Architecture — Part 1 (Computer Vision Foundation & Face Detection)

## 1. Scope & Boundary
Part 1 builds the local, modular computer vision inference layer under `backend/app/services/vision/` and verifies preprocessing, YuNet multi-face detection, conservative readability/quality checks, 5-point face alignment, and SFace embedding extraction/validation.

Out of scope for Part 1 (reserved for Part 2):
- Alembic schema extensions (`faces` table with pgvector column, `search_sessions` table, `processing_jobs` extensions).
- Celery task execution wiring against uploaded event photos and storage providers.
- Event-scoped selfie search endpoints (`/api/public/events/{event_slug}/search`), threshold calibration harness, consent/temp-session lifecycle APIs, and Phase 3 UI.

## 2. Package Architecture (`backend/app/services/vision/`)

```
raw image bytes (unmutated)
  │
  ▼  image_preprocessor.py
  │  - size check, Pillow header verify() before decoding pixels
  │  - decompression-bomb & max pixel/dimension guards
  │  - EXIF orientation transpose, grayscale/alpha/I;16 normalization
  │  - aspect-preserving resize <= vision_max_processing_dimension -> BGR uint8
  ▼
PreprocessedImage (bgr_image, scale_x, scale_y, mime_type, sha256)
  │
  ├──▶ model_loader.py + model_registry.py
  │      - Pinned OpenCV Zoo commit & SHA-256 verification
  │      - Process-singleton bundle (`VisionModelManager`) with thread locks
  │      - CPU default / CUDA->CPU fallback / degraded worker state on load failure
  │
  ▼  face_detector.py
  │  - YuNet (`cv2.FaceDetectorYN`) detects all visible faces per image
  │  - Validates geometry (NaN/Inf, score, positive size, bounds, oversized ratio)
  │  - Deterministic IoU deduplication sorted by score descending
  │  - Enforces `vision_max_faces_per_photo`
  ▼
  │  quality_checker.py
  │  - Readability metrics only (no demographic/emotion/biometric profiling):
  │    min face size, in-bounds ratio, 5-point landmark bounds & eye distance,
  │    Laplacian blur variance, brightness range, grayscale contrast std
  ▼
DetectionResult (`COMPLETED` | `COMPLETED_NO_FACES` | `PARTIALLY_COMPLETED`)
  │
  ▼  face_aligner.py
  │  - Validates image dtype/shape, box intersection, 5-point bounds & 2D span
  │  - Produces `112x112` BGR crop via `FaceRecognizerSF.alignCrop`
  ▼
  │  face_embedder.py
  │  - Extracts feature vector via `FaceRecognizerSF.feature`
  │  - Validates shape matching inspected model dimension (`128`), finiteness,
  │    non-zero norm, and L2 normalization (`||v||_2 = 1.0`)
  │  - Stamps model family, version, SHA-256, preprocessing version, and norm
  ▼
FaceEmbeddingResult (unit vector + model provenance metadata)
```

## 3. Module Responsibilities

| Module | Primary Symbols | Responsibility |
| :--- | :--- | :--- |
| `exceptions.py` | `VisionError`, `ModelUnavailableError`, `ModelVerificationError`, `ImageDecodeError`, `ImageValidationError`, `DecompressionBombError`, `FaceDetectionError`, `FaceAlignmentError`, `FaceQualityError`, `FaceEmbeddingError` | Explicit vision error codes, HTTP status mapping, and `retryable` classification (`ModelUnavailableError` / runtime inference failures = `retryable=True`; malformed inputs / bad crops = `retryable=False`). |
| `model_registry.py` | `ModelSpec`, `REGISTERED_MODELS`, `get_model_spec`, `compute_file_sha256`, `verify_model_file`, `list_registered_models` | Pins OpenCV Zoo commit `48b10fa505aeb51fbd127fc60a5c660040e823b7`, SHA-256 digests, byte sizes, licenses (`MIT` / `Apache-2.0`), I/O contracts, and normalization schemes. |
| `model_loader.py` | `VisionModelManager`, `LoadedModelBundle`, `WorkerVisionHealth`, `get_vision_model_manager`, `reset_vision_model_manager` | Thread-safe process singleton loading YuNet + SFace once per worker process, probing actual output embedding dimension (`128`), falling back from GPU to CPU, and marking worker health `degraded=True` on any verification/load failure. |
| `image_preprocessor.py` | `PreprocessingConfig`, `PreprocessedImage`, `managed_temp_dir`, `preprocess_image_bytes` | Non-mutating image validation/decode for JPEG, PNG, WebP (plus `L`, `LA`, `I;16`, `RGBA`, `P` transparency, EXIF orientation), decompression bomb guards, and guaranteed temporary-directory cleanup. |
| `quality_checker.py` | `QualityConfig`, `FaceQualityResult`, `assess_face_quality` | Conservative face crop and landmark readability checks storing quantitative metadata and rejection reasons (`face_too_small`, `out_of_bounds`, `invalid_landmarks`, `excessive_blur`, `extreme_exposure`, `low_contrast`, `empty_crop`). |
| `face_detector.py` | `BoundingBox`, `FaceLandmarks`, `DetectedFace`, `RejectedFace`, `DetectionResult`, `validate_raw_detection_row`, `deduplicate_detection_rows`, `detect_faces` | Multi-face YuNet detection with row validation, IoU deduplication (`>= 0.45`), quality filtering, coordinate rescaling to original pixels, partial completion support, and explicit empty-face handling (`COMPLETED_NO_FACES`). |
| `face_aligner.py` | `AlignedFace`, `validate_alignment_inputs`, `align_face` | Similarity alignment (`112x112` BGR) using verified 5-point landmarks with degenerate-eye/mouth and 2D collinearity guards. |
| `face_embedder.py` | `FaceEmbeddingResult`, `validate_embedding_vector`, `extract_face_embedding`, `cosine_similarity`, `check_embedding_compatibility` | Extracts SFace embeddings, rejects missing/non-numeric/wrong-dimension/non-finite/zero vectors, applies L2 normalization, and validates model provenance compatibility between query and index vectors. |

## 4. Configuration Surface (`backend/app/core/config.py`, `.env.example`)
- `VISION_MODELS_DIR=./backend/vision_models`
- `VISION_DETECTOR_MODEL=yunet_2026may`
- `VISION_RECOGNIZER_MODEL=sface_2021dec`
- `VISION_USE_GPU=false`
- `VISION_REQUIRE_MODEL_CHECKSUM=true`
- `VISION_MAX_PROCESSING_DIMENSION=2048` (`ge=320, le=8192`)
- `VISION_MIN_IMAGE_DIMENSION=32` (`ge=16, le=512`)
- `VISION_MAX_FACES_PER_PHOTO=100` (`ge=1, le=1000`)
- `VISION_MIN_FACE_SIZE=24` (`ge=12, le=512`)
- `VISION_DETECTOR_SCORE_THRESHOLD=0.6` (`ge=0.1, le=0.99`)
- `VISION_DETECTOR_NMS_THRESHOLD=0.3` (`ge=0.05, le=0.95`)
- `VISION_DETECTOR_TOP_K=5000` (`ge=50, le=20000`)
- `VISION_MIN_BLUR_VARIANCE=15.0` (`ge=0.0, le=10000.0`)
- `VISION_MIN_FACE_IN_BOUNDS_RATIO=0.5` (`ge=0.1, le=1.0`)

## 5. Thread-Safety & Degraded Worker Semantics
- Because `cv2.FaceDetectorYN.setInputSize((W, H))` mutates detector input dimensions across images, calls to `detector` and `recognizer` serialize cleanly via `LoadedModelBundle.detector_lock` and `LoadedModelBundle.recognizer_lock` per worker process without reloading model weights per image.
- Any missing file, zero-byte weight, SHA-256 mismatch, unexpected output dimension, or DNN initialization exception sets `VisionModelManager.is_degraded = True` (`healthy = False`), raises `ModelVerificationError` / `ModelUnavailableError` (`retryable=True`), and never returns `COMPLETED` or `COMPLETED_NO_FACES`.

## 6. Test Verification & Prerequisites for Part 2
- **Part 1 Gate Suite (`backend/tests/test_phase2_part1_vision.py`):** `12 passed` covering pinned registry & licenses, missing/corrupt/checksum failure -> degraded state, load-once singleton, GPU->CPU fallback, dimension guard, real ONNX CPU load/detect/alignCrop/feature extraction (`128-d` L2 vector), JPEG/PNG/WebP/EXIF/corrupt-EXIF/`L`/`LA`/`I;16`/`RGBA`/`P`, bomb/oversize/corrupt/small rejections, `managed_temp_dir` cleanup on success/exception, 0/1/2/5+ faces, max-face cap, coordinate rescaling, `PARTIALLY_COMPLETED`, invalid bbox/IoU dedup/blur/bounds quality checks, alignment landmark guards, and embedding validation/compatibility checks.
- **Full Backend Regression (`backend/tests`):** `85 passed in 217.10s`, Ruff clean.
- **Note on Real Face Detection Fixtures:** In Part 1, real ONNX weights run on CPU for empty-face detection (`COMPLETED_NO_FACES`) and SFace `alignCrop`/`feature` extraction, while positive multi-face/blur/partial geometry branches use deterministic stub detector outputs so no personal photos are stored in the repository. Part 2 should supply consented/publicly licensed multi-person & selfie-pair evaluation fixtures outside GitHub for full-pipeline and threshold calibration gates.

### Exact Prerequisites Before Starting Phase 2 Part 2
1. Extend `backend/app/models/` and create an Alembic migration (`0002_...`) adding `faces` (`vector(128)` matching `sface_2021dec`'s inspected dimension + model provenance columns + `event_id`/`photo_id` FKs), `search_sessions` (hashed token, consent version/timestamp, status, expiry), and job-tracking extensions on `processing_jobs` (`idempotency_key`, attempts, `job_type`, `last_error`).
2. Wire Celery worker tasks (`process_photo_task`) using `get_vision_model_manager().ensure_loaded()` once per worker, `get_storage_backend_for_event` to read original bytes from Local or S3 storage, transactional persistence of individual `Face` records, and retry/backoff classification driven by `VisionError.retryable`.
3. Implement event-scoped pgvector search, consent/session enforcement, immediate temp selfie/embedding cleanup, protected status/retry/statistics APIs, and the separate consented threshold calibration script.
