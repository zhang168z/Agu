"""Loopback-only local chart-sample upload and feedback API."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from agu.config import Settings
from agu.pattern_samples import (
    ChartSample,
    create_chart_sample,
    get_chart_sample,
    list_chart_samples,
    update_chart_sample_feedback,
)
from agu.storage import open_database

_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_CHUNK_BYTES = 1024 * 1024
_UPLOAD_FILE = File(...)
_REQUIRED_LABEL = Form(...)
_OPTIONAL_INSTRUMENT = Form(default=None)
_OPTIONAL_TRADE_DATE = Form(default=None)
_DEFAULT_TIMEFRAME = Form(default="daily")
_OPTIONAL_NOTES = Form(default=None)
_DEFAULT_TAGS = Form(default="[]")


class ChartSampleResponse(BaseModel):
    sample_id: str
    instrument_id: str | None
    trade_date: date | None
    timeframe: str
    label: str
    original_filename: str
    content_type: str
    image_sha256: str
    file_size_bytes: int
    notes: str | None
    tags: list[str]
    created_at: datetime
    updated_at: datetime
    image_url: str


class ChartSampleListResponse(BaseModel):
    items: list[ChartSampleResponse]
    count: int


class ChartSampleFeedbackRequest(BaseModel):
    label: Literal["preferred", "rejected", "neutral"] | None = None
    notes: str | None = None


def _response(sample: ChartSample) -> ChartSampleResponse:
    return ChartSampleResponse(
        sample_id=sample.sample_id,
        instrument_id=sample.instrument_id,
        trade_date=sample.trade_date,
        timeframe=sample.timeframe,
        label=sample.label,
        original_filename=sample.original_filename,
        content_type=sample.content_type,
        image_sha256=sample.image_sha256,
        file_size_bytes=sample.file_size_bytes,
        notes=sample.notes,
        tags=list(sample.tags),
        created_at=sample.created_at,
        updated_at=sample.updated_at,
        image_url=f"/api/v1/patterns/samples/{sample.sample_id}/image",
    )


def _detect_image(header: bytes) -> tuple[str, str]:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return ".webp", "image/webp"
    raise HTTPException(
        status_code=415,
        detail="Only PNG, JPEG, and WebP image files are accepted.",
    )


async def _store_upload(upload: UploadFile, directory: Path, sample_id: str):
    temporary = directory / f".{sample_id}.upload"
    header = bytearray()
    digest = hashlib.sha256()
    size = 0
    try:
        with temporary.open("xb") as output:
            while chunk := await upload.read(_CHUNK_BYTES):
                size += len(chunk)
                if size > _MAX_IMAGE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Chart image exceeds the 10 MB upload limit.",
                    )
                if len(header) < 16:
                    header.extend(chunk[: 16 - len(header)])
                digest.update(chunk)
                output.write(chunk)
        if size == 0:
            raise HTTPException(status_code=422, detail="Uploaded image is empty.")
        extension, content_type = _detect_image(bytes(header))
        final_path = directory / f"{sample_id}{extension}"
        os.replace(temporary, final_path)
        return final_path, extension, content_type, digest.hexdigest(), size
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()


def build_patterns_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/patterns", tags=["patterns"])

    def _open_existing_database(*, read_only: bool):
        database_path = settings.data_dir / "agu.duckdb"
        if not database_path.is_file():
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            )
        connection = open_database(settings, read_only=read_only)
        exists = connection.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema='main' AND table_name='chart_samples'
            """
        ).fetchone()[0]
        if not exists:
            connection.close()
            raise HTTPException(
                status_code=409,
                detail="Storage schema is outdated. Run the explicit storage initialization step.",
            )
        return connection

    @router.post("/samples", response_model=ChartSampleResponse, status_code=201)
    async def upload_chart_sample(
        file: UploadFile = _UPLOAD_FILE,
        label: str = _REQUIRED_LABEL,
        instrument_id: str | None = _OPTIONAL_INSTRUMENT,
        trade_date: date | None = _OPTIONAL_TRADE_DATE,
        timeframe: str = _DEFAULT_TIMEFRAME,
        notes: str | None = _OPTIONAL_NOTES,
        tags: str = _DEFAULT_TAGS,
    ) -> ChartSampleResponse:
        try:
            tag_values = json.loads(tags)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=422,
                detail="tags must be a JSON string array.",
            ) from exc
        if not isinstance(tag_values, list) or any(
            not isinstance(tag, str) for tag in tag_values
        ):
            raise HTTPException(status_code=422, detail="tags must be a JSON string array.")
        sample_id = uuid.uuid4().hex
        try:
            connection = _open_existing_database(read_only=False)
        except Exception:
            raise
        directory = settings.data_dir / "chart_samples"
        directory.mkdir(parents=True, exist_ok=True)
        final_path = None
        try:
            final_path, extension, content_type, digest, size = await _store_upload(
                file, directory, sample_id
            )
            original_filename = (file.filename or "chart").replace("\\", "/").split("/")[-1]
            original_filename = "".join(
                character for character in original_filename if character.isprintable()
            )[:255] or "chart"
            connection.execute("BEGIN TRANSACTION")
            sample = create_chart_sample(
                connection,
                sample_id=sample_id,
                instrument_id=instrument_id.strip() if instrument_id else None,
                trade_date=trade_date,
                timeframe=timeframe,
                label=label,
                image_relpath=f"chart_samples/{sample_id}{extension}",
                original_filename=original_filename,
                content_type=content_type,
                image_sha256=digest,
                file_size_bytes=size,
                notes=notes,
                tags=tag_values,
            )
            connection.execute("COMMIT")
            return _response(sample)
        except ValueError as exc:
            connection.execute("ROLLBACK")
            if final_path is not None:
                final_path.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except Exception:
                pass
            if final_path is not None:
                final_path.unlink(missing_ok=True)
            raise
        finally:
            connection.close()

    @router.get("/samples", response_model=ChartSampleListResponse)
    def query_chart_samples(
        label: str | None = None,
        instrument_id: str | None = None,
        limit: int = 100,
    ) -> ChartSampleListResponse:
        try:
            connection = _open_existing_database(read_only=True)
        except HTTPException:
            raise
        try:
            items = list_chart_samples(
                connection,
                label=label,
                instrument_id=instrument_id,
                limit=limit,
            )
            return ChartSampleListResponse(
                items=[_response(item) for item in items],
                count=len(items),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

    @router.patch("/samples/{sample_id}", response_model=ChartSampleResponse)
    def update_sample_feedback(
        sample_id: str,
        payload: ChartSampleFeedbackRequest,
    ) -> ChartSampleResponse:
        if payload.label is None and payload.notes is None:
            raise HTTPException(
                status_code=422,
                detail="At least one of label or notes must be supplied.",
            )
        try:
            connection = _open_existing_database(read_only=False)
        except HTTPException:
            raise
        try:
            connection.execute("BEGIN TRANSACTION")
            sample = update_chart_sample_feedback(
                connection,
                sample_id,
                label=payload.label,
                notes=payload.notes,
            )
            if sample is None:
                connection.execute("ROLLBACK")
                raise HTTPException(status_code=404, detail="Chart sample not found.")
            connection.execute("COMMIT")
            return _response(sample)
        except ValueError as exc:
            connection.execute("ROLLBACK")
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

    @router.get("/samples/{sample_id}/image")
    def get_chart_sample_image(sample_id: str):
        try:
            connection = _open_existing_database(read_only=True)
        except HTTPException:
            raise
        try:
            sample = get_chart_sample(connection, sample_id)
        finally:
            connection.close()
        if sample is None:
            raise HTTPException(status_code=404, detail="Chart sample not found.")
        image_root = (settings.data_dir / "chart_samples").resolve()
        image_path = (settings.data_dir / sample.image_relpath).resolve()
        if not image_path.is_relative_to(image_root) or not image_path.is_file():
            raise HTTPException(status_code=404, detail="Chart sample image is unavailable.")
        return FileResponse(
            image_path,
            media_type=sample.content_type,
            filename=sample.original_filename,
        )

    return router
