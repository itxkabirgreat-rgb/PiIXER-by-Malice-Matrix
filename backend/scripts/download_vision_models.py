"""Download and verify the exact ONNX weights pinned in app/services/vision/model_registry.py.

Uses only the Python standard library so model provisioning works before backend dependencies
are installed. Keep PINNED_MODELS synchronized with REGISTERED_MODELS.
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

SOURCE_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
MODELS = (
    (
        "face_detection_yunet_2026may.onnx",
        "models/face_detection_yunet/face_detection_yunet_2026may.onnx",
        229738,
        "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
    ),
    (
        "face_recognition_sface_2021dec.onnx",
        "models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        38696353,
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
)


def download_model(
    filename: str,
    source_path: str,
    expected_size: int,
    expected_sha256: str,
    destination: Path,
) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / filename
    if target.exists() and target.stat().st_size == expected_size:
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest == expected_sha256:
            print(f"verified existing {filename}")
            return target
    url = f"https://raw.githubusercontent.com/opencv/opencv_zoo/{SOURCE_COMMIT}/{source_path}"
    partial = target.with_suffix(target.suffix + ".part")
    digest = hashlib.sha256()
    size = 0
    try:
        response_context = urllib.request.urlopen(url, timeout=60)  # noqa: S310 - pinned HTTPS model URL
        with response_context as response, partial.open("wb") as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        actual_sha256 = digest.hexdigest()
        if size != expected_size or actual_sha256 != expected_sha256:
            raise RuntimeError(
                f"verification failed for {filename}: size={size}, sha256={actual_sha256}"
            )
        partial.replace(target)
        print(f"downloaded and verified {filename} ({size} bytes, sha256={actual_sha256})")
        return target
    finally:
        partial.unlink(missing_ok=True)


if __name__ == "__main__":
    default_dir = Path(__file__).resolve().parents[1] / "vision_models"
    output_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else default_dir
    for model in MODELS:
        download_model(*model, output_dir)
