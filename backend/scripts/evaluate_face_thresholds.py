"""Evaluate face similarity thresholds on a consented external labeled CSV.

CSV headers: left_image,right_image,same_person. Embeddings are generated locally,
held in memory only for this process, and never written to the app database or disk.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import uuid
from collections.abc import Iterable
from pathlib import Path

import numpy as np

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
from app.core.config import get_settings  # noqa: E402
from app.services.vision import (  # noqa: E402
    align_face,
    detect_faces,
    extract_face_embedding,
    get_vision_model_manager,
    preprocess_image_bytes,
)


def parse_label(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "same", "yes"}:
        return True
    if normalized in {"0", "false", "different", "no"}:
        return False
    raise ValueError(f"Invalid same_person label: {value!r}")


def counts_at_threshold(
    scores: np.ndarray, labels: np.ndarray, threshold: float
) -> dict[str, float | int]:
    predicted = scores >= threshold
    tp = int(np.count_nonzero(predicted & labels))
    fp = int(np.count_nonzero(predicted & ~labels))
    tn = int(np.count_nonzero(~predicted & ~labels))
    fn = int(np.count_nonzero(~predicted & labels))
    positives = tp + fn
    negatives = fp + tn
    return {
        "threshold": float(threshold),
        "true_positives": tp,
        "false_positives": fp,
        "true_negatives": tn,
        "false_negatives": fn,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / positives if positives else 0.0,
        "false_acceptance_rate": fp / negatives if negatives else 0.0,
        "false_rejection_rate": fn / positives if positives else 0.0,
    }


def roc_metrics(scores: np.ndarray, labels: np.ndarray) -> dict[str, object]:
    positives = int(np.count_nonzero(labels))
    negatives = len(labels) - positives
    if len(labels) < 50 or positives == 0 or negatives == 0:
        return {
            "status": "incomplete_sample",
            "reason": "ROC requires >=50 pairs and both classes",
            "auc": None,
            "points": [],
        }
    thresholds = np.r_[np.inf, np.unique(scores)[::-1], -np.inf]
    points = []
    for threshold in thresholds:
        row = counts_at_threshold(scores, labels, float(threshold))
        points.append(
            {
                "false_positive_rate": row["false_acceptance_rate"],
                "true_positive_rate": row["recall"],
            }
        )
    points.sort(key=lambda point: (point["false_positive_rate"], point["true_positive_rate"]))
    x = np.array([point["false_positive_rate"] for point in points], dtype=float)
    y = np.array([point["true_positive_rate"] for point in points], dtype=float)
    return {"status": "measured", "auc": float(np.trapezoid(y, x)), "points": points}


def embedding_for(path: Path, manager: object, settings: object) -> np.ndarray:
    raw = path.read_bytes()
    preprocessed = preprocess_image_bytes(raw, settings=settings)
    result = detect_faces(
        preprocessed,
        event_id=uuid.uuid4(),
        photo_id=uuid.uuid4(),
        model_manager=manager,
        settings=settings,
    )
    if len(result.faces) != 1:
        raise ValueError(f"Expected exactly one usable face in {path}; found {len(result.faces)}")
    face = result.faces[0]
    aligned = align_face(
        preprocessed.bgr_image,
        face_row=face.raw_processed_row,
        model_manager=manager,
        settings=settings,
    )
    return extract_face_embedding(aligned, model_manager=manager, settings=settings).vector.copy()


def evaluate(manifest: Path, candidate_thresholds: Iterable[float]) -> dict[str, object]:
    rows: list[tuple[Path, Path, bool]] = []
    with manifest.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            left, right = Path(row["left_image"]), Path(row["right_image"])
            if not left.is_absolute():
                left = manifest.parent / left
            if not right.is_absolute():
                right = manifest.parent / right
            rows.append((left, right, parse_label(row["same_person"])))
    if not rows:
        raise ValueError("Manifest has no labeled pairs")
    cfg = get_settings()
    manager = get_vision_model_manager(cfg)
    manager.ensure_loaded()
    cache: dict[Path, np.ndarray] = {}
    scores: list[float] = []
    labels: list[bool] = []
    try:
        for left, right, same in rows:
            for image_path in (left, right):
                if image_path not in cache:
                    cache[image_path] = embedding_for(image_path, manager, cfg)
            a, b = cache[left], cache[right]
            scores.append(float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))))
            labels.append(same)
        score_array = np.asarray(scores, dtype=np.float64)
        label_array = np.asarray(labels, dtype=bool)
        class_counts = {
            "same_person_pairs": int(np.count_nonzero(label_array)),
            "different_person_pairs": int(np.count_nonzero(~label_array)),
        }
        return {
            "status": "measured"
            if len(rows) >= 50 and all(class_counts.values())
            else "calibration_incomplete",
            "pair_count": len(rows),
            "class_counts": class_counts,
            "model": {
                "detector": cfg.vision_detector_model,
                "recognizer": cfg.vision_recognizer_model,
                "embedding_dimension": cfg.vision_embedding_dimension,
            },
            "thresholds": [
                counts_at_threshold(score_array, label_array, t) for t in candidate_thresholds
            ],
            "roc": roc_metrics(score_array, label_array),
            "limitations": ["Small samples are exploratory only; do not claim industry accuracy."],
        }
    finally:
        for vector in cache.values():
            vector.fill(0)
        cache.clear()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manifest", type=Path, help="External CSV; requires consented labeled image pairs"
    )
    parser.add_argument("--thresholds", default="0.35,0.40,0.45,0.50,0.55,0.60,0.65")
    parser.add_argument("--output", type=Path, help="Optional metrics-only JSON output path")
    args = parser.parse_args()
    result = evaluate(args.manifest, [float(value) for value in args.thresholds.split(",")])
    payload = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
