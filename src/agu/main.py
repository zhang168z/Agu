"""FastAPI application entry point."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agu.api.backtests import build_backtests_router
from agu.api.market_data import build_market_data_router
from agu.api.research import build_research_router
from agu.api.review import build_review_router
from agu.api.strategies import create_strategy_router
from agu.api.system import build_system_router
from agu.api.universe import build_universe_router
from agu.api.workbench import build_workbench_router
from agu.config import Settings
from agu.storage import DatabaseBusyError, InsufficientDiskSpaceError


class HealthResponse(BaseModel):
    status: str
    app: str
    data_dir: str
    data_dir_exists: bool
    free_disk_bytes: int | None
    min_free_disk_bytes: int


def _existing_parent(path: Path) -> Path:
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate


def create_app(settings: Settings | None = None) -> FastAPI:
    runtime_settings = settings or Settings.from_env()
    app = FastAPI(
        title="Agu API",
        version="0.1.0",
        description="Local-first A-share research and stock-selection platform",
    )

    @app.exception_handler(DatabaseBusyError)
    def handle_database_busy(_request, exc: DatabaseBusyError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(InsufficientDiskSpaceError)
    def handle_insufficient_disk(_request, exc: InsufficientDiskSpaceError) -> JSONResponse:
        return JSONResponse(status_code=507, content={"detail": str(exc)})

    @app.exception_handler(sqlite3.OperationalError)
    def handle_sqlite_operational(_request, exc: sqlite3.OperationalError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": f"Metadata database busy or unavailable: {exc}"},
        )

    @app.exception_handler(FileNotFoundError)
    def handle_storage_missing(_request, _exc: FileNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": "Storage is not initialized."},
        )

    @app.get("/healthz", response_model=HealthResponse, tags=["system"])
    def healthz() -> HealthResponse:
        probe_path = _existing_parent(runtime_settings.data_dir)
        free_bytes = shutil.disk_usage(probe_path).free if probe_path.exists() else None
        return HealthResponse(
            status="ok",
            app="agu",
            data_dir=str(runtime_settings.data_dir),
            data_dir_exists=runtime_settings.data_dir.exists(),
            free_disk_bytes=free_bytes,
            min_free_disk_bytes=runtime_settings.min_free_disk_gb * 1024**3,
        )

    app.include_router(build_system_router(runtime_settings))
    app.include_router(build_backtests_router(runtime_settings))
    app.include_router(build_market_data_router(runtime_settings))
    app.include_router(build_research_router(runtime_settings))
    app.include_router(build_review_router(runtime_settings))
    app.include_router(build_universe_router(runtime_settings))
    app.include_router(build_workbench_router(runtime_settings))
    app.include_router(create_strategy_router(runtime_settings))

    configured_dist = os.getenv("AGU_WEB_DIST_DIR")
    web_dist = (
        Path(configured_dist).expanduser().resolve()
        if configured_dist
        else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    )
    if (web_dist / "index.html").is_file():
        app.mount(
            "/",
            StaticFiles(directory=str(web_dist), html=True),
            name="frontend",
        )
    return app


app = create_app()
