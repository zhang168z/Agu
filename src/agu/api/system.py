"""Local storage planning and explicit database initialization endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agu.config import Settings
from agu.storage import (
    SCHEMA_VERSION,
    InsufficientDiskSpaceError,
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
        try:
            connection = initialize_database(settings)
        except InsufficientDiskSpaceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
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

    return router
