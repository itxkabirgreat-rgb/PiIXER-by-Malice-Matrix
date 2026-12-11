"""Storage provider discovery, health, usage statistics, and validation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_storage_registry
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models.event import Event
from app.models.photo import Photo
from app.models.user import User
from app.schemas.storage import (
    StorageHealthResponse,
    StorageProviderInfo,
    StorageProvidersResponse,
    StorageProviderUsage,
    StorageUsageResponse,
    StorageValidateRequest,
    StorageValidateResponse,
)
from app.services.storage.factory import StorageRegistry

router = APIRouter(prefix="/api/storage", tags=["storage"])


def _build_provider_info(
    provider: str,
    registry: StorageRegistry,
    settings: Settings,
) -> StorageProviderInfo:
    health = registry.check_health(provider)
    if provider == "local":
        return StorageProviderInfo(
            provider="local",
            display_name="LOCAL STORAGE",
            description="Store event photographs on the computer or server running GRABPIC.",
            configured=health.configured,
            available=health.available,
            healthy=health.healthy,
            missing_config=health.missing_config,
            error_message=None if health.healthy else health.message,
            destination_summary=str(settings.local_storage_root),
            details={
                "note": (
                    "Local storage uses the backend server filesystem, not the browser device."
                )
            },
        )
    return StorageProviderInfo(
        provider="s3",
        display_name="CLOUD STORAGE",
        description="Store photographs privately in a configured S3-compatible cloud bucket.",
        configured=health.configured,
        available=health.available,
        healthy=health.healthy,
        missing_config=health.missing_config,
        error_message=None if health.healthy else health.message,
        destination_summary=(
            f"Bucket: {settings.s3_bucket_name}" if settings.s3_bucket_name else "Not configured"
        ),
        details={
            "region": settings.s3_region,
            "cost_notice": "Cloud storage beyond provider free allowances incurs usage charges.",
        },
    )


@router.get("/providers", response_model=StorageProvidersResponse)
async def list_storage_providers(
    user: User = Depends(get_current_user),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> StorageProvidersResponse:
    providers = [
        _build_provider_info("local", registry, settings),
        _build_provider_info("s3", registry, settings),
    ]
    return StorageProvidersResponse(providers=providers, default_provider="local")


@router.get("/health", response_model=StorageHealthResponse)
async def get_storage_health(
    user: User = Depends(get_current_user),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> StorageHealthResponse:
    providers = [
        _build_provider_info("local", registry, settings),
        _build_provider_info("s3", registry, settings),
    ]
    local_ok = providers[0].healthy
    s3_ok = (not providers[1].configured) or providers[1].healthy
    return StorageHealthResponse(overall_healthy=(local_ok and s3_ok), providers=providers)


@router.get("/usage", response_model=StorageUsageResponse)
async def get_storage_usage(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> StorageUsageResponse:
    stmt = (
        select(
            Photo.storage_provider,
            func.count(Photo.id),
            func.coalesce(func.sum(Photo.file_size), 0),
        )
        .join(Event, Photo.event_id == Event.id)
        .where(Event.organizer_id == user.id, Photo.upload_status.in_(["uploaded", "verified"]))
        .group_by(Photo.storage_provider)
    )
    rows = (await db.execute(stmt)).all()
    db_stats = {row[0]: (int(row[1]), int(row[2])) for row in rows}

    event_rows = (
        await db.execute(
            select(Event.id, Event.storage_provider).where(Event.organizer_id == user.id)
        )
    ).all()
    events_by_provider: dict[str, list[str]] = {"local": [], "s3": []}
    for ev_id, ev_prov in event_rows:
        if ev_prov in events_by_provider:
            events_by_provider[ev_prov].append(str(ev_id))

    provider_usages: list[StorageProviderUsage] = []
    for provider_name in ("local", "s3"):
        backend = registry.get_backend(provider_name)
        health = backend.health_check()
        db_count, db_bytes = db_stats.get(provider_name, (0, 0))
        obj_count = 0
        total_bytes = 0
        err_msg: str | None = None

        if health.configured and health.healthy:
            try:
                for ev_id in events_by_provider[provider_name]:
                    stats = backend.calculate_usage(prefix=f"events/{ev_id}")
                    obj_count += stats.object_count
                    total_bytes += stats.total_bytes
            except Exception as exc:
                err_msg = f"Unable to measure live usage ({exc.__class__.__name__})"
        elif not health.healthy:
            err_msg = health.message

        if provider_name == "s3":
            warn_threshold = settings.s3_storage_warn_bytes
            exceeded = total_bytes >= warn_threshold
            est_cost = round((total_bytes / (1024**3)) * settings.s3_estimated_cost_per_gb_usd, 4)
            cost_warn = (
                "Configured cloud storage warning threshold exceeded; charges may apply."
                if exceeded
                else "Cloud usage beyond free tier allowances may incur provider charges."
            )
        else:
            warn_threshold = None
            exceeded = False
            est_cost = None
            cost_warn = None

        provider_usages.append(
            StorageProviderUsage(
                provider=provider_name,  # type: ignore[arg-type]
                configured=health.configured,
                available=health.available,
                object_count=obj_count,
                total_bytes=total_bytes,
                database_photo_count=db_count,
                database_photo_bytes=db_bytes,
                warn_threshold_bytes=warn_threshold,
                threshold_exceeded=exceeded,
                estimated_monthly_cost_usd=est_cost,
                cost_warning=cost_warn,
                error_message=err_msg,
            )
        )

    return StorageUsageResponse(
        organizer_total_photos=sum(v[0] for v in db_stats.values()),
        organizer_total_bytes=sum(v[1] for v in db_stats.values()),
        providers=provider_usages,
    )


@router.post("/validate", response_model=StorageValidateResponse)
async def validate_storage_provider(
    payload: StorageValidateRequest,
    user: User = Depends(get_current_user),
    registry: StorageRegistry = Depends(get_storage_registry),
) -> StorageValidateResponse:
    health = registry.check_health(payload.provider)
    return StorageValidateResponse(
        provider=payload.provider,
        valid=health.configured and health.healthy,
        configured=health.configured,
        healthy=health.healthy,
        missing_config=health.missing_config,
        message=health.message,
        details=health.details,
    )
