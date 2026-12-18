"""Local chart-sample metadata and explicit user feedback."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

SampleLabel = Literal["preferred", "rejected", "neutral"]
SampleTimeframe = Literal["daily", "weekly", "monthly", "intraday"]


@dataclass(frozen=True, slots=True)
class ChartSample:
    sample_id: str
    instrument_id: str | None
    trade_date: date | None
    timeframe: str
    label: str
    image_relpath: str
    original_filename: str
    content_type: str
    image_sha256: str
    file_size_bytes: int
    notes: str | None
    tags: tuple[str, ...]
    created_at: datetime
    updated_at: datetime


def _from_row(row: tuple) -> ChartSample:
    return ChartSample(
        sample_id=row[0],
        instrument_id=row[1],
        trade_date=row[2],
        timeframe=row[3],
        label=row[4],
        image_relpath=row[5],
        original_filename=row[6],
        content_type=row[7],
        image_sha256=row[8],
        file_size_bytes=int(row[9]),
        notes=row[10],
        tags=tuple(json.loads(row[11])),
        created_at=row[12],
        updated_at=row[13],
    )


def validate_sample_metadata(
    *,
    instrument_id: str | None,
    timeframe: str,
    label: str,
    original_filename: str,
    content_type: str,
    image_sha256: str,
    file_size_bytes: int,
    notes: str | None,
    tags: list[str],
) -> None:
    if timeframe not in {"daily", "weekly", "monthly", "intraday"}:
        raise ValueError("timeframe must be daily, weekly, monthly, or intraday")
    if label not in {"preferred", "rejected", "neutral"}:
        raise ValueError("label must be preferred, rejected, or neutral")
    if instrument_id is not None and (
        not instrument_id.strip() or len(instrument_id) > 32
    ):
        raise ValueError("instrument_id must be a non-empty identifier of at most 32 characters")
    if not original_filename.strip() or len(original_filename) > 255:
        raise ValueError("original_filename must contain 1 to 255 characters")
    if content_type not in {"image/png", "image/jpeg", "image/webp"}:
        raise ValueError("unsupported image content type")
    if len(image_sha256) != 64 or any(
        character not in "0123456789abcdef" for character in image_sha256.lower()
    ):
        raise ValueError("image_sha256 must be a SHA-256 hex digest")
    if not 1 <= file_size_bytes <= 10 * 1024 * 1024:
        raise ValueError("image size must be between 1 byte and 10 MB")
    if notes is not None and len(notes) > 2_000:
        raise ValueError("notes cannot exceed 2000 characters")
    if len(tags) > 20 or any(not tag.strip() or len(tag) > 40 for tag in tags):
        raise ValueError("tags must contain at most 20 non-empty values of at most 40 characters")


def create_chart_sample(
    connection,
    *,
    sample_id: str,
    instrument_id: str | None,
    trade_date: date | None,
    timeframe: str,
    label: str,
    image_relpath: str,
    original_filename: str,
    content_type: str,
    image_sha256: str,
    file_size_bytes: int,
    notes: str | None,
    tags: list[str],
) -> ChartSample:
    validate_sample_metadata(
        instrument_id=instrument_id,
        timeframe=timeframe,
        label=label,
        original_filename=original_filename,
        content_type=content_type,
        image_sha256=image_sha256,
        file_size_bytes=file_size_bytes,
        notes=notes,
        tags=tags,
    )
    if not image_relpath.startswith("chart_samples/") or ".." in image_relpath:
        raise ValueError("image_relpath must stay within the chart_samples directory")
    connection.execute(
        """
        INSERT INTO chart_samples (
            sample_id, instrument_id, trade_date, timeframe, label, image_relpath,
            original_filename, content_type, image_sha256, file_size_bytes, notes,
            tags_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            sample_id,
            instrument_id,
            trade_date,
            timeframe,
            label,
            image_relpath,
            original_filename,
            content_type,
            image_sha256,
            file_size_bytes,
            notes,
            json.dumps(tags, ensure_ascii=False),
        ],
    )
    return get_chart_sample(connection, sample_id)


def get_chart_sample(connection, sample_id: str) -> ChartSample | None:
    row = connection.execute(
        """
        SELECT sample_id, instrument_id, trade_date, timeframe, label, image_relpath,
               original_filename, content_type, image_sha256, file_size_bytes, notes,
               tags_json, created_at, updated_at
        FROM chart_samples WHERE sample_id = ?
        """,
        [sample_id],
    ).fetchone()
    return None if row is None else _from_row(row)


def list_chart_samples(
    connection,
    *,
    label: str | None = None,
    instrument_id: str | None = None,
    limit: int = 100,
) -> list[ChartSample]:
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    sql = """
        SELECT sample_id, instrument_id, trade_date, timeframe, label, image_relpath,
               original_filename, content_type, image_sha256, file_size_bytes, notes,
               tags_json, created_at, updated_at
        FROM chart_samples WHERE 1=1
    """
    params: list[object] = []
    if label is not None:
        if label not in {"preferred", "rejected", "neutral"}:
            raise ValueError("invalid sample label")
        sql += " AND label = ?"
        params.append(label)
    if instrument_id is not None:
        sql += " AND instrument_id = ?"
        params.append(instrument_id)
    sql += " ORDER BY created_at DESC, sample_id LIMIT ?"
    params.append(limit)
    return [_from_row(row) for row in connection.execute(sql, params).fetchall()]


def update_chart_sample_feedback(
    connection,
    sample_id: str,
    *,
    label: str | None,
    notes: str | None,
) -> ChartSample | None:
    if label is not None and label not in {"preferred", "rejected", "neutral"}:
        raise ValueError("invalid sample label")
    if notes is not None and len(notes) > 2_000:
        raise ValueError("notes cannot exceed 2000 characters")
    current = get_chart_sample(connection, sample_id)
    if current is None:
        return None
    connection.execute(
        """
        UPDATE chart_samples
        SET label = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
        WHERE sample_id = ?
        """,
        [
            current.label if label is None else label,
            current.notes if notes is None else notes,
            sample_id,
        ],
    )
    return get_chart_sample(connection, sample_id)
