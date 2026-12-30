"""Bounded, transactional and idempotent ingestion of normalized daily bars."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import duckdb

from agu.bulk_sql import execute_bulk_values

_DAILY_BAR_TYPES = (
    "VARCHAR",
    "DATE",
    "DECIMAL(20, 6)",
    "DECIMAL(20, 6)",
    "DECIMAL(20, 6)",
    "DECIMAL(20, 6)",
    "BIGINT",
    "DECIMAL(24, 4)",
    "VARCHAR",
    "TIMESTAMP",
    "VARCHAR",
)
_DAILY_BAR_VERSION_TYPES = (
    "VARCHAR",
    "DATE",
    "DECIMAL(20, 6)",
    "DECIMAL(20, 6)",
    "DECIMAL(20, 6)",
    "DECIMAL(20, 6)",
    "BIGINT",
    "DECIMAL(24, 4)",
    "VARCHAR",
    "TIMESTAMP",
    "VARCHAR",
    "VARCHAR",
)


@dataclass(frozen=True, slots=True)
class DailyBar:
    instrument_id: str
    trade_date: date | str
    open: Decimal | str | int | float
    high: Decimal | str | int | float
    low: Decimal | str | int | float
    close: Decimal | str | int | float
    volume: int | str
    turnover: Decimal | str | int | float | None = None
    source_asof: datetime | str | None = None


@dataclass(frozen=True, slots=True)
class IngestionResult:
    batch_id: str
    rows_processed: int
    batch_size: int


def _decimal(value: Any, field: str, *, optional: bool = False) -> Decimal | None:
    if value is None and optional:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a valid decimal value") from exc
    if not result.is_finite():
        raise ValueError(f"{field} must be finite")
    return result


def _source_timestamp(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        raise ValueError("source_asof must be timezone-aware")
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _normalize_bar(bar: DailyBar, source: str, batch_id: str) -> tuple[Any, ...]:
    instrument_id = bar.instrument_id.strip()
    if not instrument_id:
        raise ValueError("instrument_id cannot be empty")
    trade_date = (
        date.fromisoformat(bar.trade_date)
        if isinstance(bar.trade_date, str)
        else bar.trade_date
    )
    if isinstance(trade_date, datetime) or not isinstance(trade_date, date):
        raise ValueError("trade_date must be a date or ISO date string")

    open_price = _decimal(bar.open, "open")
    high_price = _decimal(bar.high, "high")
    low_price = _decimal(bar.low, "low")
    close_price = _decimal(bar.close, "close")
    turnover = _decimal(bar.turnover, "turnover", optional=True)
    assert open_price is not None
    assert high_price is not None
    assert low_price is not None
    assert close_price is not None

    if min(open_price, high_price, low_price, close_price) <= 0:
        raise ValueError("OHLC prices must be positive")
    if high_price < max(open_price, close_price, low_price):
        raise ValueError("high must be >= open, close, and low")
    if low_price > min(open_price, close_price, high_price):
        raise ValueError("low must be <= open, close, and high")
    if turnover is not None and turnover < 0:
        raise ValueError("turnover cannot be negative")
    if isinstance(bar.volume, bool):
        raise ValueError("volume must be a non-negative integer")
    try:
        volume = int(bar.volume)
    except (TypeError, ValueError) as exc:
        raise ValueError("volume must be a non-negative integer") from exc
    if str(volume) != str(bar.volume).strip() or volume < 0:
        raise ValueError("volume must be a non-negative integer")

    return (
        instrument_id,
        trade_date,
        open_price,
        high_price,
        low_price,
        close_price,
        volume,
        turnover,
        source,
        _source_timestamp(bar.source_asof),
        batch_id,
    )



def _daily_bar_version(normalized: tuple[Any, ...]) -> tuple[Any, ...] | None:
    source_asof = normalized[9]
    if source_asof is None:
        return None
    payload = [
        normalized[0],
        normalized[1].isoformat(),
        *(format(value.normalize(), "f") for value in normalized[2:6]),
        normalized[6],
        None if normalized[7] is None else format(normalized[7].normalize(), "f"),
        normalized[8],
        source_asof.isoformat(),
    ]
    payload_hash = hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return (
        normalized[0],
        normalized[1],
        normalized[2],
        normalized[3],
        normalized[4],
        normalized[5],
        normalized[6],
        normalized[7],
        normalized[8],
        source_asof,
        payload_hash,
        normalized[10],
    )


def _prefer_daily_bar(candidate: tuple[Any, ...], current: tuple[Any, ...]) -> bool:
    candidate_asof = candidate[9]
    current_asof = current[9]
    if current_asof is None:
        return True
    if candidate_asof is None:
        return False
    if candidate_asof != current_asof:
        return candidate_asof > current_asof
    candidate_version = _daily_bar_version(candidate)
    current_version = _daily_bar_version(current)
    assert candidate_version is not None and current_version is not None
    return candidate_version[10] < current_version[10]


_INSERT_DAILY_BAR_VERSION = """
INSERT INTO daily_bar_versions (
    instrument_id, trade_date, open, high, low, close, volume, turnover,
    source, source_asof, payload_hash, ingest_batch_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (
    instrument_id, trade_date, source, source_asof, payload_hash
) DO NOTHING
"""


_UPSERT_DAILY_BAR = """
INSERT INTO daily_bars (
    instrument_id, trade_date, open, high, low, close, volume, turnover,
    source, source_asof, ingest_batch_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (instrument_id, trade_date) DO UPDATE SET
    open = excluded.open,
    high = excluded.high,
    low = excluded.low,
    close = excluded.close,
    volume = excluded.volume,
    turnover = excluded.turnover,
    source = excluded.source,
    source_asof = excluded.source_asof,
    ingest_batch_id = excluded.ingest_batch_id,
    ingested_at = now()
WHERE daily_bars.source_asof IS NULL
   OR (excluded.source_asof IS NOT NULL AND excluded.source_asof > daily_bars.source_asof
)
"""


def ingest_daily_bars(
    connection: duckdb.DuckDBPyConnection,
    rows: Iterable[DailyBar],
    *,
    source: str,
    batch_id: str,
    batch_size: int = 5_000,
) -> IngestionResult:
    """Ingest rows in bounded chunks; the complete batch commits or rolls back atomically."""
    source = source.strip()
    batch_id = batch_id.strip()
    if not source:
        raise ValueError("source cannot be empty")
    if not batch_id:
        raise ValueError("batch_id cannot be empty")
    if batch_size < 1 or batch_size > 50_000:
        raise ValueError("batch_size must be between 1 and 50000")

    started_at = datetime.now(UTC).replace(tzinfo=None)
    processed = 0
    connection.execute("BEGIN TRANSACTION")
    try:
        existing = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id = ?", [batch_id]
        ).fetchone()
        if existing is not None:
            if str(existing[0]) != "failed":
                raise ValueError(f"batch_id already exists: {batch_id}")
            connection.execute("DELETE FROM data_batches WHERE batch_id = ?", [batch_id])
        connection.execute(
            """
            INSERT INTO data_batches (batch_id, dataset, source, status, started_at)
            VALUES (?, 'daily_bars', ?, 'running', ?)
            """,
            [batch_id, source, started_at],
        )

        chunk: dict[tuple[str, date], tuple[Any, ...]] = {}
        version_chunk: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        for bar in rows:
            normalized = _normalize_bar(bar, source, batch_id)
            key = (normalized[0], normalized[1])
            current = chunk.get(key)
            if current is None or _prefer_daily_bar(normalized, current):
                chunk[key] = normalized
            versioned = _daily_bar_version(normalized)
            if versioned is not None:
                version_key = (
                    versioned[0],
                    versioned[1],
                    versioned[8],
                    versioned[9],
                    versioned[10],
                )
                version_chunk[version_key] = versioned
            if len(chunk) >= batch_size:
                execute_bulk_values(
                    connection, _UPSERT_DAILY_BAR, _DAILY_BAR_TYPES, list(chunk.values())
                )
                processed += len(chunk)
                chunk.clear()
            if len(version_chunk) >= batch_size:
                execute_bulk_values(
                    connection,
                    _INSERT_DAILY_BAR_VERSION,
                    _DAILY_BAR_VERSION_TYPES,
                    list(version_chunk.values()),
                )
                version_chunk.clear()

        if chunk:
            execute_bulk_values(
                connection, _UPSERT_DAILY_BAR, _DAILY_BAR_TYPES, list(chunk.values())
            )
            processed += len(chunk)
        if version_chunk:
            execute_bulk_values(
                connection,
                _INSERT_DAILY_BAR_VERSION,
                _DAILY_BAR_VERSION_TYPES,
                list(version_chunk.values()),
            )
        if processed == 0:
            raise ValueError("daily-bar batch is empty")

        connection.execute(
            """
            UPDATE data_batches
            SET status = 'succeeded', finished_at = CURRENT_TIMESTAMP, row_count = ?
            WHERE batch_id = ?
            """,
            [processed, batch_id],
        )
        connection.execute("COMMIT")
        return IngestionResult(batch_id=batch_id, rows_processed=processed, batch_size=batch_size)
    except Exception as exc:
        connection.execute("ROLLBACK")
        try:
            connection.execute(
                """
                INSERT INTO data_batches
                (batch_id, dataset, source, status, started_at, finished_at, row_count,
                 details_json)
                VALUES (?, 'daily_bars', ?, 'failed', ?, CURRENT_TIMESTAMP, 0, ?)
                """,
                [
                    batch_id,
                    source,
                    started_at,
                    json.dumps({"error": str(exc)[:1000]}, ensure_ascii=False),
                ],
            )
        except duckdb.ConstraintException:
            pass
        raise


def ingest_daily_bars_file(
    connection: duckdb.DuckDBPyConnection,
    file_path: Path | str,
    *,
    source: str,
    batch_id: str,
    batch_size: int = 5_000,
    temp_directory: Path | str | None = None,
) -> IngestionResult:
    """Stream a CSV/Parquet file into the existing transactional daily-bar importer."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".csv", ".parquet", ".pq"}:
        raise ValueError("file_path must reference a .csv or .parquet file")
    if batch_size < 1 or batch_size > 50_000:
        raise ValueError("batch_size must be between 1 and 50000")

    reader_config = {"memory_limit": "512MB", "threads": "2"}
    if temp_directory is not None:
        reader_temp = Path(temp_directory).expanduser().resolve()
        reader_temp.mkdir(parents=True, exist_ok=True)
        reader_config["temp_directory"] = str(reader_temp)
    reader = duckdb.connect(":memory:", config=reader_config)
    try:
        reader.execute("SET TimeZone = 'UTC'")
        reader_function = (
            "read_csv_auto(?, header = true, sample_size = 20480, all_varchar = true)"
            if path.suffix.lower() == ".csv"
            else "read_parquet(?)"
        )
        try:
            schema_cursor = reader.execute(
                f"SELECT * FROM {reader_function} LIMIT 0",
                [str(path)],
            )
        except duckdb.Error as exc:
            raise ValueError("Input file could not be read as CSV or Parquet.") from exc
        columns = {str(column[0]).casefold() for column in schema_cursor.description}
        required = {
            "instrument_id",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "source_asof",
        }
        missing = sorted(required - columns)
        if missing:
            raise ValueError(
                "Input file is missing required columns: " + ", ".join(missing)
            )
        turnover_expression = (
            "CAST(turnover AS VARCHAR)"
            if "turnover" in columns
            else "NULL::VARCHAR"
        )
        query = f"""
            SELECT
                CAST(instrument_id AS VARCHAR),
                CAST(trade_date AS VARCHAR),
                CAST(open AS VARCHAR),
                CAST(high AS VARCHAR),
                CAST(low AS VARCHAR),
                CAST(close AS VARCHAR),
                CAST(volume AS VARCHAR),
                {turnover_expression},
                CAST(source_asof AS VARCHAR)
            FROM {reader_function}
        """
        try:
            cursor = reader.execute(query, [str(path)])
        except duckdb.Error as exc:
            raise ValueError("Input file could not be streamed with the expected schema.") from exc

        def iter_rows():
            while True:
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    if row[8] is None:
                        raise ValueError("source_asof must be present and timezone-aware")
                    yield DailyBar(
                        instrument_id=row[0],
                        trade_date=row[1],
                        open=row[2],
                        high=row[3],
                        low=row[4],
                        close=row[5],
                        volume=row[6],
                        turnover=row[7],
                        source_asof=row[8],
                    )

        return ingest_daily_bars(
            connection,
            iter_rows(),
            source=source,
            batch_id=batch_id,
            batch_size=batch_size,
        )
    finally:
        reader.close()
