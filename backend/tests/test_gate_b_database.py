"""Gate B — PostgreSQL + pgvector schema, migrations, constraints, and persistence tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.models.event import Event
from app.models.photo import Photo
from app.models.user import User
from app.services.auth.passwords import hash_password


async def test_alembic_current_matches_head(db_session: AsyncSession) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("path_separator", "os")
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    expected_head = ScriptDirectory.from_config(alembic_cfg).get_current_head()
    version = (
        await db_session.execute(text("SELECT version_num FROM alembic_version"))
    ).scalar_one()
    assert version == expected_head
    assert expected_head == "0003_phase2_search_sessions"


def test_alembic_downgrade_and_upgrade_roundtrip() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("path_separator", "os")
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


async def test_unique_email_constraint_enforced(db_session: AsyncSession) -> None:
    pw = hash_password("StrongPass123!")
    u1 = User(name="Alice", email="dup@uni.edu", password_hash=pw)
    db_session.add(u1)
    await db_session.commit()

    u2 = User(name="Bob", email="dup@uni.edu", password_hash=pw)
    db_session.add(u2)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_event_and_photo_foreign_keys_and_invalid_fk_rejected(
    db_session: AsyncSession,
) -> None:
    # Invalid organizer FK must fail
    bad_event = Event(
        organizer_id=uuid.uuid4(),
        name="Orphan Event",
        event_date=datetime.now(UTC),
        public_slug="orphan-evt-1",
        storage_provider="local",
    )
    db_session.add(bad_event)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Valid user -> event -> photo relationship
    user = User(name="Org", email="org@uni.edu", password_hash=hash_password("StrongPass123!"))
    db_session.add(user)
    await db_session.flush()

    event = Event(
        organizer_id=user.id,
        name="Convocation 2026",
        event_date=datetime.now(UTC),
        public_slug="convocation-2026-abc",
        storage_provider="s3",
    )
    db_session.add(event)
    await db_session.flush()

    photo = Photo(
        event_id=event.id,
        storage_provider="s3",
        storage_key=f"events/{event.id}/originals/{uuid.uuid4()}.jpg",
        original_filename="stage.jpg",
        file_hash="a" * 64,
        mime_type="image/jpeg",
        file_size=12345,
        width=800,
        height=600,
        upload_status="verified",
        processing_status="QUEUED",
    )
    db_session.add(photo)
    await db_session.commit()
    await db_session.refresh(photo)

    assert photo.created_at.tzinfo is not None
    assert photo.updated_at.tzinfo is not None
    assert event.storage_provider == "s3"
    assert photo.storage_provider == "s3"


async def test_transaction_rollback_leaves_no_partial_state(db_session: AsyncSession) -> None:
    user = User(
        name="Rollback Org",
        email="rb@uni.edu",
        password_hash=hash_password("StrongPass123!"),
    )
    db_session.add(user)
    await db_session.flush()
    await db_session.rollback()

    factory = get_session_factory()
    async with factory() as verify_sess:
        found = (
            await verify_sess.execute(text("SELECT count(*) FROM users WHERE email='rb@uni.edu'"))
        ).scalar_one()
        assert found == 0


async def test_pgvector_vector_type_operations_work(db_session: AsyncSession) -> None:
    dist = (
        await db_session.execute(text("SELECT '[1,0,0]'::vector <-> '[0,1,0]'::vector"))
    ).scalar_one()
    assert dist == pytest.approx(2**0.5, rel=1e-5)
