"""Phase 2 Part 4: deterministic upload-to-search integration and calibration metrics."""

from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from sqlalchemy import func, select

from app.core.database import get_sync_session_factory
from app.models.face import Face
from app.models.photo import Photo
from app.services.photos import service as photo_service
from app.services.storage.factory import StorageRegistry
from app.tasks.photo_processing import process_photo_task
from scripts.evaluate_face_thresholds import counts_at_threshold, roc_metrics
from tests.conftest import csrf_headers, register_and_login
from tests.test_phase2_part3_search_privacy import _build_stub_vision_manager, _face_row, _unit_vec


def _group_photo_bytes() -> bytes:
    """Create a synthetic group scene; detector and recognizer are deterministic stubs."""
    image = Image.new("RGB", (640, 360), "#d8e8fa")
    draw = ImageDraw.Draw(image)
    for x, color in ((130, "#edc7a6"), (320, "#c89472"), (510, "#f0d2ae")):
        draw.ellipse((x - 55, 75, x + 55, 185), fill=color)
        draw.rectangle((x - 70, 175, x + 70, 350), fill="#355c7d")
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=90)
    return output.getvalue()


@pytest.mark.asyncio
async def test_upload_to_consent_search_and_original_retrieval(
    client, test_settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise API upload/storage/job/index/search/media with stubbed vectors, end to end."""
    await register_and_login(client, email="part4-integration@uni.edu")
    event_response = await client.post(
        "/api/events",
        json={
            "name": "Part 4 Integration",
            "event_date": "2026-12-25T10:00:00Z",
            "storage_provider": "local",
        },
        headers=csrf_headers(client),
    )
    assert event_response.status_code == 201, event_response.text
    event = event_response.json()

    queued: list[uuid.UUID] = []
    monkeypatch.setattr(
        photo_service,
        "enqueue_photo_processing",
        lambda photo_id, **_kw: queued.append(photo_id) or "stub-task",
    )
    photo_bytes = _group_photo_bytes()
    upload = await client.post(
        f"/api/events/{event['id']}/photos",
        files=[("files", ("group.jpg", photo_bytes, "image/jpeg"))],
        headers=csrf_headers(client),
    )
    assert upload.status_code == 200, upload.text
    item = upload.json()["items"][0]
    assert item["status"] == "uploaded"
    photo_id = uuid.UUID(item["photo_id"])
    assert queued == [photo_id]

    download = await client.get(f"/api/photos/{photo_id}?variant=original")
    assert download.status_code == 200
    assert hashlib.sha256(download.content).digest() == hashlib.sha256(photo_bytes).digest()
    duplicate = await client.post(
        f"/api/events/{event['id']}/photos",
        files=[("files", ("same-group.jpg", photo_bytes, "image/jpeg"))],
        headers=csrf_headers(client),
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate_files"] == 1
    assert queued == [photo_id]

    expected_vector = _unit_vec(128, 13)
    manager = _build_stub_vision_manager(
        tmp_path / "integration-models",
        det_rows=np.asarray(
            [
                _face_row(40, 35, 100, 120, 0.97),
                _face_row(260, 35, 100, 120, 0.96),
                _face_row(480, 35, 100, 120, 0.95),
            ],
            dtype=np.float32,
        ),
        query_vec=expected_vector,
    )
    monkeypatch.setattr(
        "app.services.jobs.pipeline.get_vision_model_manager", lambda *_args: manager
    )
    monkeypatch.setattr(
        "app.services.search.service.get_vision_model_manager", lambda *_args: manager
    )
    session_factory = get_sync_session_factory()
    monkeypatch.setattr("app.tasks.photo_processing.get_settings", lambda: test_settings)
    monkeypatch.setattr(
        "app.tasks.photo_processing.get_sync_session_factory", lambda: session_factory
    )
    task_result = process_photo_task.apply(args=[str(photo_id)])
    processed = task_result.get()
    assert processed["status"] == "COMPLETED"
    assert processed["faces_detected"] == 3

    with session_factory() as session:
        photo = session.get(Photo, photo_id)
        assert photo is not None and photo.faces_count == 3
        face_count = session.scalar(select(func.count(Face.id)).where(Face.photo_id == photo_id))
        assert face_count == 3
        original_key = photo.storage_key
        provider = photo.storage_provider
    stored_original = StorageRegistry(test_settings).get_backend(provider).get(original_key)
    assert hashlib.sha256(stored_original).digest() == hashlib.sha256(photo_bytes).digest()

    qr = (await client.get(f"/api/events/{event['id']}/qr")).json()
    event_token = qr["public_url"].rsplit("/e/", 1)[1]
    consent = await client.post(
        f"/api/public/events/{event['public_slug']}/consent",
        json={"accepted": True, "consent_version": test_settings.search_consent_version},
        headers={"X-Event-Token": event_token},
    )
    assert consent.status_code == 200, consent.text
    search = await client.post(
        f"/api/public/events/{event['public_slug']}/search",
        files=[("file", ("selfie.jpg", photo_bytes, "image/jpeg"))],
        headers={"X-Event-Token": event_token, "X-Search-Token": consent.json()["search_token"]},
    )
    assert search.status_code == 200, search.text
    result = search.json()
    assert result["total_matches"] == 1
    assert result["results"][0]["photo_id"] == str(photo_id)
    assert result["results"][0]["matched_face_count"] == 3
    matched_original = await client.get(result["results"][0]["download_url"])
    assert matched_original.status_code == 200
    assert hashlib.sha256(matched_original.content).digest() == hashlib.sha256(photo_bytes).digest()
    status = await client.get(
        f"/api/public/search/{result['search_id']}/status",
        headers={"X-Search-Token": consent.json()["search_token"]},
    )
    assert status.status_code == 200 and status.json()["temp_cleaned"] is True
    with session_factory() as session:
        assert (
            session.scalar(
                select(func.count(Photo.id)).where(Photo.event_id == uuid.UUID(event["id"]))
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count(Face.id)).where(Face.event_id == uuid.UUID(event["id"]))
            )
            == 1
        )


def test_calibration_metric_counts_and_roc_gating() -> None:
    scores = np.asarray([0.91, 0.78, 0.82, 0.24, 0.40, 0.33], dtype=np.float64)
    labels = np.asarray([True, True, False, False, False, True], dtype=bool)
    row = counts_at_threshold(scores, labels, 0.75)
    assert (
        row["true_positives"],
        row["false_positives"],
        row["true_negatives"],
        row["false_negatives"],
    ) == (2, 1, 3, 0)
    assert row["precision"] == pytest.approx(2 / 3)
    assert row["recall"] == 1.0
    assert row["false_acceptance_rate"] == pytest.approx(1 / 3)
    assert row["false_rejection_rate"] == 0.0
    assert roc_metrics(scores, labels)["status"] == "incomplete_sample"
    large_scores = np.tile(scores, 9)
    large_labels = np.tile(labels, 9)
    roc = roc_metrics(large_scores, large_labels)
    assert roc["status"] == "measured"
    assert 0.0 <= roc["auc"] <= 1.0
