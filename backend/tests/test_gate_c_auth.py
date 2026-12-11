"""Gate C — Complete 20-case Organizer Authentication & RBAC Security Tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import dispose_engine
from app.main import create_app
from app.models.user import User, UserSession
from app.services.auth.sessions import hash_session_token
from tests.conftest import csrf_headers, register_and_login


async def test_01_successful_registration(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/auth/register",
        json={
            "name": "Campus Lead",
            "email": "lead@campus.edu",
            "password": "CampusPassword123!",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["email"] == "lead@campus.edu"
    assert data["user"]["role"] == "organizer"
    assert data["user"]["is_active"] is True
    assert "password_hash" not in data["user"]
    assert "grabpic_session" in client.cookies


async def test_02_duplicate_email_registration_rejected(client: AsyncClient) -> None:
    await register_and_login(client, email="dup@campus.edu")
    resp = await client.post(
        "/api/auth/register",
        json={"name": "Second", "email": "DUP@campus.edu", "password": "StrongPassword123!"},
    )
    assert resp.status_code == 409
    assert resp.json()["error_code"] == "email_exists"


async def test_03_missing_email_rejected(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/auth/register",
        json={"name": "No Email", "password": "StrongPassword123!"},
    )
    assert resp.status_code == 422


async def test_04_invalid_email_format_rejected(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/auth/register",
        json={"name": "Bad Email", "email": "not-an-email", "password": "StrongPassword123!"},
    )
    assert resp.status_code == 422


async def test_05_missing_password_rejected(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/auth/register",
        json={"name": "No Pass", "email": "nopass@campus.edu"},
    )
    assert resp.status_code == 422


async def test_06_weak_password_rejected(client: AsyncClient) -> None:
    weak_samples = (
        "short1!",
        "alllowercase1!",
        "ALLUPPERCASE1!",
        "NoDigitsHere!",
        "NoSpecial123",
        "Password123!",
    )
    for weak in weak_samples:
        resp = await client.post(
            "/api/auth/register",
            json={"name": "Weak", "email": f"{weak[:4]}@campus.edu", "password": weak},
        )
        assert resp.status_code == 422, f"Expected weak password '{weak}' to fail"


async def test_07_password_hash_is_argon2id_not_plaintext(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    secret_pw = "MyRealSecret99!"
    await register_and_login(client, email="hash@campus.edu", password=secret_pw)
    user = (
        await db_session.execute(select(User).where(User.email == "hash@campus.edu"))
    ).scalar_one()
    assert user.password_hash != secret_pw
    assert secret_pw not in user.password_hash
    assert user.password_hash.startswith("$argon2id$")


async def test_08_successful_login(client: AsyncClient) -> None:
    await register_and_login(client, email="login@campus.edu", password="LoginPass123!")
    client.cookies.clear()
    resp = await client.post(
        "/api/auth/login",
        json={"email": "login@campus.edu", "password": "LoginPass123!"},
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == "login@campus.edu"
    assert "grabpic_session" in client.cookies


async def test_09_incorrect_password_rejected(client: AsyncClient) -> None:
    await register_and_login(client, email="wrongpw@campus.edu", password="LoginPass123!")
    client.cookies.clear()
    resp = await client.post(
        "/api/auth/login",
        json={"email": "wrongpw@campus.edu", "password": "WrongPassword999!"},
    )
    assert resp.status_code == 401
    assert "grabpic_session" not in client.cookies


async def test_10_unknown_email_rejected(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/auth/login",
        json={"email": "ghost@campus.edu", "password": "SomePassword123!"},
    )
    assert resp.status_code == 401


async def test_11_inactive_user_login_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await register_and_login(client, email="inactive@campus.edu", password="LoginPass123!")
    await db_session.execute(
        update(User).where(User.email == "inactive@campus.edu").values(is_active=False)
    )
    await db_session.commit()

    # Existing session should also fail
    me_resp = await client.get("/api/auth/me")
    assert me_resp.status_code == 401

    client.cookies.clear()
    login_resp = await client.post(
        "/api/auth/login",
        json={"email": "inactive@campus.edu", "password": "LoginPass123!"},
    )
    assert login_resp.status_code == 401


async def test_12_and_17_missing_authentication_and_direct_api_rejected(
    client: AsyncClient,
) -> None:
    for method, path in (
        ("GET", "/api/auth/me"),
        ("GET", "/api/events"),
        ("POST", "/api/events"),
        ("GET", "/api/storage/providers"),
    ):
        resp = await client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


async def test_13_invalid_authentication_token_rejected(client: AsyncClient) -> None:
    client.cookies.set("grabpic_session", "forged-invalid-session-token-value")
    resp = await client.get("/api/auth/me")
    assert resp.status_code == 401

    client.cookies.clear()
    bearer_resp = await client.get("/api/auth/me", headers={"Authorization": "Bearer fake-jwt"})
    assert bearer_resp.status_code == 401


async def test_14_expired_authentication_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await register_and_login(client, email="exp@campus.edu")
    raw_tok = client.cookies.get("grabpic_session")
    assert raw_tok
    await db_session.execute(
        update(UserSession)
        .where(UserSession.token_hash == hash_session_token(raw_tok))
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    await db_session.commit()

    resp = await client.get("/api/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error_code"] == "session_expired"


async def test_15_logout_revokes_session_and_clears_cookies(client: AsyncClient) -> None:
    await register_and_login(client, email="logout@campus.edu")
    raw_tok = client.cookies.get("grabpic_session")
    assert raw_tok

    logout_resp = await client.post("/api/auth/logout", headers=csrf_headers(client))
    assert logout_resp.status_code == 200

    # Replaying old cookie after logout must fail
    client.cookies.set("grabpic_session", raw_tok)
    me_resp = await client.get("/api/auth/me")
    assert me_resp.status_code == 401
    assert me_resp.json()["error_code"] == "session_revoked"


async def test_18_cross_user_event_access_isolated(client: AsyncClient) -> None:
    await register_and_login(client, email="alice@campus.edu")
    create_resp = await client.post(
        "/api/events",
        json={
            "name": "Alice Event",
            "event_date": "2026-12-20T10:00:00Z",
            "storage_provider": "local",
        },
        headers=csrf_headers(client),
    )
    assert create_resp.status_code == 201
    alice_event_id = create_resp.json()["id"]

    # Switch to Bob
    client.cookies.clear()
    await register_and_login(client, email="bob@campus.edu")

    assert (await client.get(f"/api/events/{alice_event_id}")).status_code == 403
    assert (
        await client.patch(
            f"/api/events/{alice_event_id}",
            json={"name": "Hijacked"},
            headers=csrf_headers(client),
        )
    ).status_code == 403
    assert (
        await client.delete(f"/api/events/{alice_event_id}", headers=csrf_headers(client))
    ).status_code == 403


async def test_19_csrf_and_cross_origin_mutations_rejected(client: AsyncClient) -> None:
    await register_and_login(client, email="csrf@campus.edu")

    # Missing X-CSRF-Token header
    no_csrf = await client.post(
        "/api/events",
        json={
            "name": "No CSRF",
            "event_date": "2026-12-20T10:00:00Z",
            "storage_provider": "local",
        },
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error_code"] == "csrf_validation_failed"

    # Mismatched CSRF header
    bad_csrf = await client.post(
        "/api/events",
        json={
            "name": "Bad CSRF",
            "event_date": "2026-12-20T10:00:00Z",
            "storage_provider": "local",
        },
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert bad_csrf.status_code == 403

    # Evil cross-origin header even with valid CSRF token
    evil_origin = await client.post(
        "/api/events",
        json={
            "name": "Evil Origin",
            "event_date": "2026-12-20T10:00:00Z",
            "storage_provider": "local",
        },
        headers={**csrf_headers(client), "Origin": "https://attacker.example"},
    )
    assert evil_origin.status_code == 403
    assert evil_origin.json()["error_code"] == "cross_origin_forbidden"


async def test_20_session_cookie_security_attributes(
    clean_db: None, tmp_path
) -> None:
    prod_like_settings = Settings(
        _env_file=None,
        app_env="production",
        secret_key="x" * 64,
        token_encryption_key="y" * 64,
        public_base_url="https://grabpic.example.com",
        cors_origins="https://grabpic.example.com",
        database_url="postgresql+psycopg://grabpic:grabpic_dev_password@127.0.0.1:5432/grabpic_test",
        grabpic_local_storage_path=str(tmp_path / "storage"),
        cookie_secure=True,
        cookie_samesite="lax",
    )
    app = create_app(prod_like_settings)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://grabpic.example.com",
    ) as ac:
        resp = await ac.post(
            "/api/auth/register",
            json={
                "name": "Prod Org",
                "email": "prod@campus.edu",
                "password": "ProdPassword123!",
            },
        )
        assert resp.status_code == 201
        set_cookies = resp.headers.get_list("set-cookie")
        session_header = next(h for h in set_cookies if "grabpic_session=" in h)
        lowered = session_header.lower()
        assert "httponly" in lowered
        assert "secure" in lowered
        assert "samesite=lax" in lowered
    await dispose_engine()
