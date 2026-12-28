"""Loopback-only local chart-sample upload and feedback API."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from agu.config import Settings
from agu.pattern_forward import evaluate_forward_returns
from agu.pattern_learning import scan_market_by_pattern_preferences
from agu.pattern_matching import find_similar_patterns
from agu.pattern_samples import (
    ChartSample,
    create_chart_sample,
    get_chart_sample,
    list_chart_samples,
    update_chart_sample_feedback,
)
from agu.storage import API_WRITE_LOCK, open_api_database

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


class PatternMatchResponse(BaseModel):
    instrument_id: str
    name: str
    exchange: str
    start_date: date
    end_date: date
    similarity_pct: float


class ForwardHorizonSummaryResponse(BaseModel):
    horizon_sessions: int
    observations: int
    mean_return_pct: float | None
    median_return_pct: float | None
    positive_rate_pct: float | None
    best_return_pct: float | None
    worst_return_pct: float | None


class ForwardOutcomeResponse(BaseModel):
    instrument_id: str
    event_date: date
    returns_pct: dict[int, float | None]


class ForwardRegimeHorizonSummaryResponse(BaseModel):
    regime_phase: str
    horizon_sessions: int
    observations: int
    mean_return_pct: float | None
    median_return_pct: float | None
    positive_rate_pct: float | None


class ForwardEvaluationResponse(BaseModel):
    horizons: list[int]
    outcomes: list[ForwardOutcomeResponse]
    summaries: list[ForwardHorizonSummaryResponse]
    non_overlapping_match_count: int
    overlap_excluded_count: int
    non_overlapping_summaries: list[ForwardHorizonSummaryResponse]
    regime_index_id: str | None
    regime_classified_matches: int
    regime_unavailable_matches: int
    regime_coverage_pct: float | None
    regime_summaries: list[ForwardRegimeHorizonSummaryResponse]
    limitations: list[str]


class SimilarPatternResponse(BaseModel):
    sample_id: str
    sample_label: str
    sample_instrument_id: str
    sample_trade_date: date
    asof: datetime
    window_sessions: int
    candidates_scanned: int
    method: str
    limitations: list[str]
    matches: list[PatternMatchResponse]
    forward_evaluation: ForwardEvaluationResponse


class SampleProfileSummaryResponse(BaseModel):
    total_samples: int
    preferred_samples: int
    rejected_samples: int
    neutral_samples: int
    usable_preferred_signatures: int
    usable_rejected_signatures: int
    unusable_sample_ids: list[str]


class PatternPreferenceMatchResponse(BaseModel):
    instrument_id: str
    name: str
    exchange: str
    start_date: date
    end_date: date
    best_preferred_similarity_pct: float | None
    best_preferred_sample_id: str | None
    best_rejected_similarity_pct: float | None
    best_rejected_sample_id: str | None
    preference_score: float


class PatternPreferenceScanResponse(BaseModel):
    trade_date: date
    asof: datetime
    window_sessions: int
    profile: SampleProfileSummaryResponse
    candidates_scanned: int
    matches: list[PatternPreferenceMatchResponse]
    warnings: list[str]
    limitations: list[str]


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
        del read_only
        database_path = settings.data_dir / "agu.duckdb"
        if not database_path.is_file():
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            )
        connection = open_api_database(settings)
        exists = connection.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema='main'
              AND table_name IN (
                  'chart_samples', 'instrument_master_versions', 'trade_calendar_versions',
                  'market_review_versions'
              )
            """
        ).fetchone()[0]
        if exists != 4:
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
            with API_WRITE_LOCK:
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
        with API_WRITE_LOCK:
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


    @router.get(
        "/samples/{sample_id}/similar",
        response_model=SimilarPatternResponse,
    )
    def similar_chart_patterns(
        sample_id: str,
        asof: datetime,
        lookback_sessions: int = Query(default=120, ge=60, le=250),
        limit: int = Query(default=20, ge=1, le=100),
        regime_index_id: str | None = Query(default=None, min_length=1, max_length=32),
    ) -> SimilarPatternResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        connection = _open_existing_database(read_only=True)
        try:
            if get_chart_sample(connection, sample_id) is None:
                raise HTTPException(status_code=404, detail="Chart sample not found.")
            try:
                result = find_similar_patterns(
                    connection,
                    sample_id=sample_id,
                    asof=asof,
                    lookback_sessions=lookback_sessions,
                    limit=limit,
                )
            except LookupError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if regime_index_id is not None:
                regime_index_id = regime_index_id.strip()
                if not regime_index_id:
                    raise HTTPException(
                        status_code=422,
                        detail="regime_index_id cannot be empty",
                    )
            forward = evaluate_forward_returns(
                connection,
                result.matches,
                asof=asof,
                regime_index_id=regime_index_id,
            )
            return SimilarPatternResponse(
                sample_id=result.sample_id,
                sample_label=result.sample_label,
                sample_instrument_id=result.sample_instrument_id,
                sample_trade_date=result.sample_trade_date,
                asof=result.asof,
                window_sessions=result.window_sessions,
                candidates_scanned=result.candidates_scanned,
                method=result.method,
                limitations=[
                    (
                        "Only samples with a linked instrument_id, trade_date, "
                        "and daily timeframe can be matched."
                    ),
                    (
                        "Uses immutable instrument and daily-bar source versions that "
                        "were ingested and available by the requested asof cutoff; "
                        "ambiguous same-timestamp versions are excluded."
                    ),
                    (
                        "This is a query-time point-in-time snapshot, not a "
                        "survivorship-free universe reconstructed separately for every "
                        "historical candidate date. Historical listing/delisting coverage "
                        "depends on provider reference-data history."
                    ),
                    (
                        "Schema migration does not invent historical instrument snapshots; "
                        "only timestamped imports populate the new version table. Existing "
                        "databases need a fresh timestamped reference-data import."
                    ),
                    (
                        "Exchange sessions use immutable calendar versions available "
                        "by query-time asof; the matcher does not reconstruct a separate "
                        "calendar snapshot for each historical candidate date."
                    ),
                    (
                        "Similarity is a normalized OHLCV shape distance, not a "
                        "probability, forecast, or trading signal."
                    ),
                    (
                        "Forward outcomes use daily-bar and exchange-calendar versions "
                        "available and ingested by the requested asof cutoff; horizons "
                        "after that cutoff or a calendar continuity gap are unavailable."
                    ),
                    (
                        "Forward outcomes are descriptive close-to-close statistics, "
                        "not executable backtest returns."
                    ),
                    (
                        "Overlap-controlled summaries keep the highest-similarity "
                        "non-overlapping windows per instrument. Regime breakdowns use "
                        "persisted same-event-date market reviews; pass regime_index_id "
                        "when multiple benchmark indices are stored."
                    ),
                ],
                forward_evaluation=ForwardEvaluationResponse(
                    horizons=list(forward.horizons),
                    outcomes=[
                        ForwardOutcomeResponse(
                            instrument_id=item.instrument_id,
                            event_date=item.event_date,
                            returns_pct=item.returns_pct,
                        )
                        for item in forward.outcomes
                    ],
                    summaries=[
                        ForwardHorizonSummaryResponse(
                            horizon_sessions=item.horizon_sessions,
                            observations=item.observations,
                            mean_return_pct=item.mean_return_pct,
                            median_return_pct=item.median_return_pct,
                            positive_rate_pct=item.positive_rate_pct,
                            best_return_pct=item.best_return_pct,
                            worst_return_pct=item.worst_return_pct,
                        )
                        for item in forward.summaries
                    ],
                    non_overlapping_match_count=forward.non_overlapping_match_count,
                    overlap_excluded_count=forward.overlap_excluded_count,
                    non_overlapping_summaries=[
                        ForwardHorizonSummaryResponse(
                            horizon_sessions=item.horizon_sessions,
                            observations=item.observations,
                            mean_return_pct=item.mean_return_pct,
                            median_return_pct=item.median_return_pct,
                            positive_rate_pct=item.positive_rate_pct,
                            best_return_pct=item.best_return_pct,
                            worst_return_pct=item.worst_return_pct,
                        )
                        for item in forward.non_overlapping_summaries
                    ],
                    regime_index_id=forward.regime_index_id,
                    regime_classified_matches=forward.regime_classified_matches,
                    regime_unavailable_matches=forward.regime_unavailable_matches,
                    regime_coverage_pct=forward.regime_coverage_pct,
                    regime_summaries=[
                        ForwardRegimeHorizonSummaryResponse(
                            regime_phase=item.regime_phase,
                            horizon_sessions=item.horizon_sessions,
                            observations=item.observations,
                            mean_return_pct=item.mean_return_pct,
                            median_return_pct=item.median_return_pct,
                            positive_rate_pct=item.positive_rate_pct,
                        )
                        for item in forward.regime_summaries
                    ],
                    limitations=list(forward.limitations),
                ),
                matches=[
                    PatternMatchResponse(
                        instrument_id=item.instrument_id,
                        name=item.name,
                        exchange=item.exchange,
                        start_date=item.start_date,
                        end_date=item.end_date,
                        similarity_pct=item.similarity_pct,
                    )
                    for item in result.matches
                ],
            )
        finally:
            connection.close()

    @router.get("/preference-scan", response_model=PatternPreferenceScanResponse)
    def preference_scan(
        trade_date: date,
        asof: datetime,
        limit: int = Query(default=20, ge=1, le=100),
        min_preferred_similarity_pct: float = Query(default=0.0, ge=0.0, le=100.0),
    ) -> PatternPreferenceScanResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        connection = _open_existing_database(read_only=True)
        try:
            try:
                result = scan_market_by_pattern_preferences(
                    connection,
                    trade_date=trade_date,
                    asof=asof,
                    limit=limit,
                    min_preferred_similarity_pct=min_preferred_similarity_pct,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return PatternPreferenceScanResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                window_sessions=result.window_sessions,
                profile=SampleProfileSummaryResponse(
                    total_samples=result.profile.total_samples,
                    preferred_samples=result.profile.preferred_samples,
                    rejected_samples=result.profile.rejected_samples,
                    neutral_samples=result.profile.neutral_samples,
                    usable_preferred_signatures=result.profile.usable_preferred_signatures,
                    usable_rejected_signatures=result.profile.usable_rejected_signatures,
                    unusable_sample_ids=list(result.profile.unusable_sample_ids),
                ),
                candidates_scanned=result.candidates_scanned,
                matches=[
                    PatternPreferenceMatchResponse(
                        instrument_id=item.instrument_id,
                        name=item.name,
                        exchange=item.exchange,
                        start_date=item.start_date,
                        end_date=item.end_date,
                        best_preferred_similarity_pct=item.best_preferred_similarity_pct,
                        best_preferred_sample_id=item.best_preferred_sample_id,
                        best_rejected_similarity_pct=item.best_rejected_similarity_pct,
                        best_rejected_sample_id=item.best_rejected_sample_id,
                        preference_score=item.preference_score,
                    )
                    for item in result.matches
                ],
                warnings=list(result.warnings),
                limitations=list(result.limitations),
            )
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
