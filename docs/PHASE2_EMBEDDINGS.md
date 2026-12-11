# GRABPIC Phase 2 — SFace Embeddings, Validation & pgvector Strategy

## 1. Model Output Verification & Vector Contract
- **Model:** OpenCV Zoo `sface_2021dec` (`face_recognition_sface_2021dec.onnx`, Apache-2.0, SHA-256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`).
- **Dynamic Dimension Inspection:** Rather than assuming dimensions from tutorials, `VisionModelManager._create_and_probe()` feeds a `112x112x3` BGR probe crop into `FaceRecognizerSF.feature()` at worker boot and asserts that the actual returned vector shape matches the configured dimension (`128`), raising `ModelVerificationError(error_code="vision_model_dimension_mismatch")` on divergence.
- **Provenance Recorded per Face Row (`faces` table):**
  - `detection_model`, `detection_model_version` (`yunet_2026may` / `2026may`)
  - `model_family` (`sface`), `model_version` (`2021dec`), `model_checksum` (SHA-256 hex), `embedding_dimension` (`128`), `preprocessing_version` (`v1_bgr_exif_l2`), `normalization` (`l2`).

## 2. Strict Pre-Persistence & Pre-Search Validation (`validate_embedding_vector`)
Every extracted or queried embedding passes through `validate_embedding_vector()` before persistence (`persist_photo_faces_sync` / `_async`) and before vector comparison (`search_event_faces_exact_*`):
1. Rejects `None` / missing vectors (`missing_embedding`).
2. Rejects booleans or non-numeric types (`invalid_embedding_type`).
3. Enforces exact length == `128` (`embedding_dimension_mismatch`) in `float32`.
4. Rejects `NaN`, `+Inf`, or `-Inf` entries (`non_finite_embedding`).
5. Rejects zero or near-zero norm vectors `||v||_2 <= 1e-6` (`zero_embedding_vector`).
6. Normalizes to unit L2 norm (`normalized = v / ||v||_2`) so pgvector cosine distance matches Euclidean unit-sphere geometry (`1 - cosine_distance == dot(u, v)`).
7. Production code never generates random vectors; deterministic synthetic vectors exist only inside `backend/tests/`.

## 3. Compatibility & Non-Mixing Guard
- `check_embedding_compatibility()` and repository helpers `check_event_embedding_compatibility_sync` / `_async` verify that stored embeddings for a target `event_id` match the active query model's `model_family`, `model_version`, `model_checksum`, `embedding_dimension`, and `preprocessing_version`.
- `search_event_faces_exact_sync` / `_async` apply all five compatibility predicates in SQL `WHERE` alongside `Face.event_id == event_id`, and when `reject_incompatible_index=True`, reject queries against events containing mixed/stale embeddings with `FaceEmbeddingError(error_code="incompatible_embedding_model")` so incompatible vectors are never compared.

## 4. Exact Vector Search Choice (vs HNSW / IVFFlat)
- **Decision:** GRABPIC Phase 2 Part 2 uses **exact `pgvector` cosine distance** (`Face.embedding.cosine_distance(query_list)`) backed by a composite B-tree index (`ix_faces_event_model_compat` on `(event_id, model_family, model_version, model_checksum, preprocessing_version, embedding_dimension)`) rather than an HNSW or IVFFlat approximate nearest-neighbor index.
- **Rationale:**
  - Every vector query in GRABPIC is strictly event-scoped (`WHERE event_id = :event_id`) and model-compatible, restricting candidate sets to the faces within a single event (typically tens to a few thousand vectors rather than global multi-million scans).
  - Exact search yields 100% recall with zero index build/memory overhead and zero risk of small-subset ANN recall drops or empty probe lists without benchmark justification.
  - Approximate indexes (e.g., partial/partitioned HNSW) can be evaluated cleanly in future scaling benchmarks once real large-event latency/recall measurements indicate exact scan latency becomes material.

## 5. Metric Consistency & API Exposure Rules
- `FaceVectorMatch.similarity = 1.0 - float(cosine_distance)` (clamped to `[-1.0, 1.0]`), matching `cosine_similarity(u, v)` on unit vectors within floating-point tolerance (`< 1e-4`).
- Similarity score is raw cosine similarity in `[-1.0, 1.0]`, **not** a calibrated identity probability. Threshold calibration requires consented labeled same-person/different-person datasets in Part 3.
- Public & organizer API schemas (`FaceDetectionSummaryResponse`, `EventFaceStatisticsResponse`, `PhotoProcessingStatusResponse`) never return `Face.embedding` arrays.

## Labeled-pair evaluation status

The implementation provides backend/scripts/evaluate_face_thresholds.py for consented external image pairs. It computes real embeddings with the active local models and reports TP, FP, TN, FN, precision, recall, false-acceptance and false-rejection rates at candidate thresholds. ROC/AUC is emitted only with at least 50 labeled pairs and both classes. Images/vectors are not written to the production database. No labeled dataset has been supplied, so threshold calibration is INCOMPLETE and these vectors do not establish identity accuracy.
