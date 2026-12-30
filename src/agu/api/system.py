"""Local storage planning and explicit database initialization endpoints."""

from __future__ import annotations

from datetime import date, datetime

import duckdb
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agu.config import Settings
from agu.providers.fqgate import (
    FQGATE_ATTRIBUTION,
    FqgateError,
    FqgateMarketDataProvider,
    FqgateSettings,
)
from agu.storage import (
    API_WRITE_LOCK,
    SCHEMA_VERSION,
    DatabaseBusyError,
    InsufficientDiskSpaceError,
    _is_lock_conflict,
    initialize_database,
    inspect_storage,
)


class StoragePlanResponse(BaseModel):
    data_dir: str
    database_path: str
    data_dir_exists: bool
    database_exists: bool
    free_disk_bytes: int
    required_free_disk_bytes: int
    can_initialize: bool


class StorageInitializeResponse(BaseModel):
    status: str
    database_path: str
    schema_version: int
    tables: list[str]


class ProviderTermsResponse(BaseModel):
    provider_id: str
    display_name: str
    license_name: str
    terms_url: str
    allowed_use: str
    redistribution: str
    reviewed_at: date
    enabled: bool


class ProviderHealthProbeResponse(BaseModel):
    ready: bool
    status: str
    checked_at: datetime | None = None
    error: str | None = None


class FqgateProviderStatusResponse(BaseModel):
    provider_id: str
    enabled: bool
    base_url: str
    terms: ProviderTermsResponse
    attribution: str
    health: ProviderHealthProbeResponse | None = None


def build_system_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/system", tags=["system"])

    @router.get("/storage/plan", response_model=StoragePlanResponse)
    def storage_plan() -> StoragePlanResponse:
        plan = inspect_storage(settings)
        return StoragePlanResponse(
            data_dir=str(plan.data_dir),
            database_path=str(plan.database_path),
            data_dir_exists=plan.data_dir_exists,
            database_exists=plan.database_exists,
            free_disk_bytes=plan.free_disk_bytes,
            required_free_disk_bytes=plan.required_free_disk_bytes,
            can_initialize=plan.can_initialize,
        )

    @router.post("/storage/initialize", response_model=StorageInitializeResponse)
    def storage_initialize() -> StorageInitializeResponse:
        with API_WRITE_LOCK:
            try:
                connection = initialize_database(settings)
            except InsufficientDiskSpaceError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except duckdb.IOException as exc:
                if _is_lock_conflict(exc):
                    raise DatabaseBusyError("数据同步进行中，请稍后重试") from exc
                raise
            try:
                tables = [
                    row[0]
                    for row in connection.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema='main' ORDER BY table_name"
                    ).fetchall()
                ]
                return StorageInitializeResponse(
                    status="ready",
                    database_path=str(settings.data_dir / "agu.duckdb"),
                    schema_version=SCHEMA_VERSION,
                    tables=tables,
                )
            finally:
                connection.close()

    @router.get("/providers/fqgate", response_model=FqgateProviderStatusResponse)
    def fqgate_provider_status(probe: bool = False) -> FqgateProviderStatusResponse:
        try:
            fqgate_settings = FqgateSettings.from_env()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        provider = FqgateMarketDataProvider(fqgate_settings)
        terms = provider.terms
        health: ProviderHealthProbeResponse | None = None
        if probe:
            try:
                status = provider.check_health()
                health = ProviderHealthProbeResponse(
                    ready=status.ready,
                    status=status.status,
                    checked_at=status.checked_at,
                )
            except FqgateError as exc:
                health = ProviderHealthProbeResponse(
                    ready=False,
                    status="unavailable",
                    error=str(exc),
                )
        return FqgateProviderStatusResponse(
            provider_id=terms.provider_id,
            enabled=terms.enabled,
            base_url=fqgate_settings.base_url,
            terms=ProviderTermsResponse(
                provider_id=terms.provider_id,
                display_name=terms.display_name,
                license_name=terms.license_name,
                terms_url=terms.terms_url,
                allowed_use=terms.allowed_use,
                redistribution=terms.redistribution,
                reviewed_at=terms.reviewed_at,
                enabled=terms.enabled,
            ),
            attribution=FQGATE_ATTRIBUTION,
            health=health,
        )

    return router
