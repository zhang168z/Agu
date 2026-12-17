"""FastAPI application entry point."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel

from agu.config import settings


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


def create_app() -> FastAPI:
    app = FastAPI(
        title="Agu API",
        version="0.1.0",
        description="Local-first A-share research and stock-selection platform",
    )

    @app.get("/healthz", response_model=HealthResponse, tags=["system"])
    def healthz() -> HealthResponse:
        probe_path = _existing_parent(settings.data_dir)
        free_bytes = shutil.disk_usage(probe_path).free if probe_path.exists() else None
        return HealthResponse(
            status="ok",
            app="agu",
            data_dir=str(settings.data_dir),
            data_dir_exists=settings.data_dir.exists(),
            free_disk_bytes=free_bytes,
            min_free_disk_bytes=settings.min_free_disk_gb * 1024**3,
        )

    return app


app = create_app()
