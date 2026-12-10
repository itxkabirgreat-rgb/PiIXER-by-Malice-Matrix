"""Gate E — Complete 15-case Dynamic QR Generation, Decoding, and Rotation Tests."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET

import cv2
import numpy as np
import pytest
import zxingcpp
from httpx import ASGITransport, AsyncClient
from PIL import Image, ImageDraw

from app.core.config import Settings, get_settings
from app.core.database import dispose_engine
from app.core.exceptions import ValidationAppError
from app.main import create_app
from app.services.qr.service import generate_raw_event_token, validate_public_base_url
from tests.conftest import TEST_DATABASE_URL, csrf_headers, register_and_login


def decode_qr_png(png_bytes: bytes) -> str:
    """Decode QR PNG bytes using zxing-cpp and verify with OpenCV QRCodeDetector."""
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    z_results = zxingcpp.read_barcodes(img)
    assert z_results, "zxing-cpp failed to decode QR PNG"
    decoded_zx = z_results[0].text

    arr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    detector = cv2.QRCodeDetector()
    decoded_cv, _, _ = detector.detectAndDecode(arr)
    if decoded_cv:
        assert decoded_cv == decoded_zx
    return decoded_zx


def decode_qr_svg(svg_bytes: bytes) -> str:
    """Rasterize SVG <path> QR geometry onto a PIL canvas and decode with zxing-cpp."""
    root = ET.fromstring(svg_bytes.decode("utf-8"))  # noqa: S314
    ns = {"svg": "http://www.w3.org/2000/svg"}
    path_el = root.find(".//svg:path", ns)
    if path_el is None:
        path_el = root.find(".//path")
    assert path_el is not None, "SVG QR missing <path> element"
    d_attr = path_el.attrib["d"]

    # Parse qrcode SvgPathImage path segments: "M x,y H x2 V y2 H x z" or "M x y H ..."
    coords = re.findall(
        r"M\s*([0-9.]+)[,\s]+([0-9.]+)\s*H\s*([0-9.]+)\s*V\s*([0-9.]+)\s*H\s*[0-9.]+\s*[zZ]",
        d_attr,
    )
    assert coords, f"Unable to parse SVG QR rectangles from path: {d_attr[:120]}"

    vb = root.attrib.get("viewBox", "0 0 100 100").split()
    vb_w = float(vb[2])
    vb_h = float(vb[3])
    scale = 10
    canvas = Image.new("RGB", (int(vb_w * scale) + 40, int(vb_h * scale) + 40), "white")
    draw = ImageDraw.Draw(canvas)
    for x1, y1, x2, y2 in coords:
        fx1, fy1, fx2, fy2 = float(x1), float(y1), float(x2), float(y2)
        draw.rectangle(
            [fx1 * scale + 20, fy1 * scale + 20, fx2 * scale + 20, fy2 * scale + 20],
            fill="black",
        )
    results = zxingcpp.read_barcodes(canvas)
    assert results, "Failed to decode rasterized SVG QR code"
    return results[0].text


async def _create_event(ac: AsyncClient, name: str) -> dict:
    resp = await ac.post(
        "/api/events",
        json={
            "name": name,
            "event_date": "2026-12-25T09:00:00Z",
            "storage_provider": "local",
        },
        headers=csrf_headers(ac),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_01_to_04_create_events_and_decode_png_and_svg(client: AsyncClient) -> None:
    await register_and_login(client, email="qr1@uni.edu")
    ev1 = await _create_event(client, "Tech Fest 2026")
    ev2 = await _create_event(client, "Alumni Gala 2026")

    meta1 = (await client.get(f"/api/events/{ev1['id']}/qr")).json()
    meta2 = (await client.get(f"/api/events/{ev2['id']}/qr")).json()
    assert meta1["public_url"] != meta2["public_url"]

    png1 = await client.get(f"/api/events/{ev1['id']}/qr?format=png")
    assert png1.status_code == 200
    assert png1.headers["content-type"] == "image/png"
    assert decode_qr_png(png1.content) == meta1["public_url"]

    svg1 = await client.get(f"/api/events/{ev1['id']}/qr?format=svg")
    assert svg1.status_code == 200
    assert "image/svg+xml" in svg1.headers["content-type"]
    assert decode_qr_svg(svg1.content) == meta1["public_url"]


async def test_05_06_13_14_public_base_url_validation_and_updates(
    clean_db: None, tmp_path
) -> None:
    # 13. Invalid/missing base URL fails safely
    with pytest.raises(ValidationAppError):
        validate_public_base_url("", app_env="development")
    with pytest.raises(ValidationAppError):
        validate_public_base_url("not-a-url", app_env="development")

    # 6. Localhost allowed in development, rejected in production
    base_dev, is_local = validate_public_base_url("http://localhost:3000", app_env="development")
    assert is_local is True and base_dev == "http://localhost:3000"
    with pytest.raises(ValidationAppError):
        validate_public_base_url("http://localhost:3000", app_env="production")

    # 5 & 14. PUBLIC_BASE_URL respected and changing base URL updates generated QR links
    local_dir = tmp_path / "qr_storage"
    local_dir.mkdir()
    s1 = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(local_dir),
        public_base_url="https://grabpic.university.edu",
        cookie_secure=False,
    )
    app1 = create_app(s1)
    app1.dependency_overrides[get_settings] = lambda: s1

    async with AsyncClient(
        transport=ASGITransport(app=app1), base_url="http://localhost:8000"
    ) as ac:
        await register_and_login(ac, email="baseurl@uni.edu")
        ev = await _create_event(ac, "Base URL Test")
        qr1 = (await ac.get(f"/api/events/{ev['id']}/qr")).json()
        assert qr1["public_url"].startswith("https://grabpic.university.edu/e/")
        assert qr1["is_localhost_url"] is False
        png1 = await ac.get(f"/api/events/{ev['id']}/qr?format=png")
        assert decode_qr_png(png1.content) == qr1["public_url"]
        cookies = dict(ac.cookies)
        csrf_tok = ac.cookies.get("grabpic_csrf", "")

    await dispose_engine()

    # Simulate restart with updated PUBLIC_BASE_URL (e.g. new tunnel or domain)
    s2 = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(local_dir),
        public_base_url="https://new-domain.example.org",
        cookie_secure=False,
    )
    app2 = create_app(s2)
    app2.dependency_overrides[get_settings] = lambda: s2
    async with AsyncClient(
        transport=ASGITransport(app=app2),
        base_url="http://localhost:8000",
        cookies=cookies,
    ) as ac2:
        regen = await ac2.post(
            f"/api/events/{ev['id']}/qr/regenerate",
            json={"rotate_token": False},
            headers={"X-CSRF-Token": csrf_tok},
        )
        assert regen.status_code == 200
        qr2 = regen.json()
        assert qr2["public_url"].startswith("https://new-domain.example.org/e/")
        png2 = await ac2.get(f"/api/events/{ev['id']}/qr?format=png")
        assert decode_qr_png(png2.content) == qr2["public_url"]
    await dispose_engine()


async def test_07_to_11_qr_isolation_revocation_rotation_inactive_and_auth(
    client: AsyncClient,
) -> None:
    await register_and_login(client, email="qr_owner@uni.edu")
    ev1 = await _create_event(client, "Event One")
    ev2 = await _create_event(client, "Event Two")

    url1 = (await client.get(f"/api/events/{ev1['id']}/qr")).json()["public_url"]
    url2 = (await client.get(f"/api/events/{ev2['id']}/qr")).json()["public_url"]
    tok1 = url1.rsplit("/e/", 1)[1]
    tok2 = url2.rsplit("/e/", 1)[1]
    assert tok1 != tok2

    # Public resolution returns strictly matching event
    pub1 = await client.get(f"/api/public/events/{tok1}")
    assert pub1.status_code == 200
    assert pub1.json()["name"] == "Event One"

    # 10 & 8. Rotate token -> old token revoked & fails, new token works
    regen = await client.post(
        f"/api/events/{ev1['id']}/qr/regenerate",
        json={"rotate_token": True},
        headers=csrf_headers(client),
    )
    assert regen.status_code == 200
    new_tok1 = regen.json()["public_url"].rsplit("/e/", 1)[1]
    assert new_tok1 != tok1

    old_lookup = await client.get(f"/api/public/events/{tok1}")
    assert old_lookup.status_code == 403
    assert old_lookup.json()["error_code"] == "event_token_revoked"
    assert (await client.get(f"/api/public/events/{new_tok1}")).status_code == 200

    # 9. Deactivate event -> public QR fails & organizer QR download rejected
    await client.patch(
        f"/api/events/{ev1['id']}",
        json={"status": "inactive"},
        headers=csrf_headers(client),
    )
    inactive_pub = await client.get(f"/api/public/events/{new_tok1}")
    assert inactive_pub.status_code == 403
    assert inactive_pub.json()["error_code"] == "event_inactive"
    assert (await client.get(f"/api/events/{ev1['id']}/qr")).status_code == 409

    # 11 & 7. Unauthenticated or second organizer cannot download QR
    client.cookies.clear()
    assert (await client.get(f"/api/events/{ev2['id']}/qr?format=png")).status_code == 401
    await register_and_login(client, email="other_qr@uni.edu")
    assert (await client.get(f"/api/events/{ev2['id']}/qr?format=png")).status_code == 403


def test_12_event_token_randomness_entropy() -> None:
    tokens = {generate_raw_event_token() for _ in range(100)}
    assert len(tokens) == 100
    assert all(len(t) >= 40 for t in tokens)


async def test_15_qr_works_after_application_restart(clean_db: None, tmp_path) -> None:
    local_dir = tmp_path / "restart_qr"
    local_dir.mkdir()
    settings = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        grabpic_local_storage_path=str(local_dir),
        public_base_url="http://localhost:3000",
        cookie_secure=False,
    )
    app1 = create_app(settings)
    app1.dependency_overrides[get_settings] = lambda: settings
    async with AsyncClient(
        transport=ASGITransport(app=app1), base_url="http://localhost:8000"
    ) as ac1:
        await register_and_login(ac1, email="restart_qr@uni.edu")
        ev = await _create_event(ac1, "Restart QR Event")
        qr_before = (await ac1.get(f"/api/events/{ev['id']}/qr")).json()
        cookies = dict(ac1.cookies)
    await dispose_engine()

    app2 = create_app(settings)
    app2.dependency_overrides[get_settings] = lambda: settings
    async with AsyncClient(
        transport=ASGITransport(app=app2),
        base_url="http://localhost:8000",
        cookies=cookies,
    ) as ac2:
        png_after = await ac2.get(f"/api/events/{ev['id']}/qr?format=png")
        assert png_after.status_code == 200
        assert decode_qr_png(png_after.content) == qr_before["public_url"]
    await dispose_engine()
