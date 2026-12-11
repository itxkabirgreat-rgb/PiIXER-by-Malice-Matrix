# GRABPIC Phase 2 — Local Computer Vision Model Provenance & Licenses

## 1. Local Inference Policy
- **Zero Paid / Remote Biometric APIs:** All face detection, alignment, and embedding inference runs strictly locally inside the Python process using OpenCV DNN (`opencv-python-headless==5.1.0.95`), Pillow (`13.0.0`), and NumPy (`2.5.5`). No Gemini, cloud vision, or remote facial-recognition APIs are invoked.
- **License Separation:** Python package licenses (e.g., Apache-2.0 / MIT / BSD for OpenCV, Pillow, NumPy) do **not** automatically govern pretrained ONNX weights. Model weights are tracked individually in `backend/app/services/vision/model_registry.py`, pinned by exact commit SHA and SHA-256 digest, and verified at load time.
- **Preserved Notice Files:** Original upstream license notices are preserved on disk inside `backend/vision_models/`:
  - `backend/vision_models/face_detection_yunet.LICENSE.txt` (`1085` bytes, SHA-256 `c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958`)
  - `backend/vision_models/face_recognition_sface.LICENSE.txt` (`11358` bytes, SHA-256 `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`)

## 2. Official Source & Pinned Commit
- **Upstream Repository:** `https://github.com/opencv/opencv_zoo`
- **Pinned Commit SHA:** `48b10fa505aeb51fbd127fc60a5c660040e823b7`

## 3. Model Inventory, Checksums & Technical Contracts

| Registry Key | Role | Filename | Bytes | SHA-256 | License | Input Contract | Output Contract | Normalization / Preprocessing |
| :--- | :--- | :--- | ---: | :--- | :--- | :--- | :--- | :--- |
| `yunet_2026may` *(default active)* | Detector | `face_detection_yunet_2026may.onnx` | 229,738 | `ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0` | MIT | `BGR uint8` image with dynamic `(W, H)` via `setInputSize` | `[N, 15]` floats: `[x, y, w, h, rx, ry, lx, ly, nx, ny, rmx, rmy, lmx, lmy, score]` | `v1_bgr_exif_l2` / `none` |
| `yunet_2023mar` *(registered alt, not active)* | Detector | `face_detection_yunet_2023mar.onnx` | 232,589 | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | MIT | `BGR uint8` image matched to `setInputSize` (OpenCV 4.x fallback) | `[N, 15]` floats (bbox, 5 landmarks, score) | `v1_bgr_exif_l2` / `none` |
| `sface_2021dec` *(default active)* | Recognizer | `face_recognition_sface_2021dec.onnx` | 38,696,353 | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` | Apache-2.0 | `112x112` `BGR uint8` aligned crop from `FaceRecognizerSF.alignCrop` | `128`-dim `float32` embedding (verified at load time) | `v1_bgr_exif_l2` / `l2` (`\|\|v\|\|_2 = 1.0`) |

## 4. Attribution & Dataset Notes
- **YuNet (`yunet_2026may`, `yunet_2023mar`):**
  - Source path: `models/face_detection_yunet/face_detection_yunet_2026may.onnx` (and `face_detection_yunet_2023mar.onnx`)
  - License & Copyright: MIT License — `Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>; OpenCV Zoo contributors`
  - Training dataset notice: Trained on WIDER FACE; check WIDER FACE terms for dataset usage restrictions while local inference ONNX weights are distributed under the MIT License in OpenCV Zoo.
- **SFace (`sface_2021dec`):**
  - Source path: `models/face_recognition_sface/face_recognition_sface_2021dec.onnx`
  - License & Attribution: Apache License 2.0 — `SFace contributed by Yaoyao Zhong (Apache-2.0); ONNX conversion by Chengrui Wang; OpenCV Zoo contributors`

## 5. Runtime Verification & Guardrails
- `VisionModelManager.ensure_loaded()` calls `verify_model_file(..., require_checksum=cfg.vision_require_model_checksum)` before instantiating OpenCV DNN handles.
- If a weight file is missing, empty (0 bytes), resized, or its SHA-256 differs from `REGISTERED_MODELS`, loading raises `ModelVerificationError` (subclass of `ModelUnavailableError`), marks the worker health state `degraded=True`, and prevents any job or photo from being marked processed.
- Upon model creation (`_create_and_probe`), the loader executes a CPU/device smoke probe (`FaceRecognizerSF.feature` on a `112x112x3` array) and inspects the real returned vector dimension rather than assuming `128`. Any mismatch fails fast with `vision_model_dimension_mismatch`.

## Clean checkout model provisioning

The ONNX files are intentionally ignored by Git. From the repository root run python backend/scripts/download_vision_models.py before building Docker images or starting inference. The downloader uses the registry-pinned OpenCV Zoo commit, streams to a temporary file, validates expected bytes and SHA-256, then atomically installs each weight. Existing valid files are re-used. License notices remain tracked alongside the model directory.
