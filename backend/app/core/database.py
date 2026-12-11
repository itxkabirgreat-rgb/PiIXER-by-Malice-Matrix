"""SQLAlchemy 2.x database engine, session factory, and Base metadata."""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import Engine, MetaData, create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    settings = get_settings()
    if settings.app_env == "test":
        return create_async_engine(settings.database_url, poolclass=NullPool)
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=get_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async database session."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Close async & sync database connection pools cleanly on shutdown."""
    if get_engine.cache_info().currsize > 0:
        await get_engine().dispose()
        get_engine.cache_clear()
        get_session_factory.cache_clear()
    dispose_sync_engine()


@lru_cache(maxsize=1)
def get_sync_engine() -> Engine:
    """Return synchronous SQLAlchemy Engine (psycopg v3) for Celery worker tasks."""
    settings = get_settings()
    if settings.app_env == "test":
        return create_engine(settings.database_url, poolclass=NullPool)
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )


@lru_cache(maxsize=1)
def get_sync_session_factory() -> sessionmaker[Session]:
    """Return cached synchronous Session factory for Celery workers."""
    return sessionmaker(
        bind=get_sync_engine(),
        class_=Session,
        expire_on_commit=False,
        autoflush=False,
    )


def dispose_sync_engine() -> None:
    """Dispose synchronous database engine pool."""
    if get_sync_engine.cache_info().currsize > 0:
        get_sync_engine().dispose()
        get_sync_engine.cache_clear()
        get_sync_session_factory.cache_clear()
