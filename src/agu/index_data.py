"""Validated and bounded import of broad-market index daily bars."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb

from agu.bulk_sql import execute_bulk_values

_INDEX_BAR_TYPES = (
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
)
_INDEX_BAR_VERSION_TYPES = (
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
class IndexBar:
    index_id: str
    trade_date: date | str
    open: Decimal | str | int | float
    high: Decimal | str | int | float
    low: Decimal | str | int | float
    close: Decimal | str | int | float
    volume: int | str
    turnover: Decimal | str | int | float | None = None
    source_asof: datetime | str | None = None


def _number(value, field: str, *, optional: bool = False):
    if value is None and optional:
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a valid decimal") from exc
    if not number.is_finite():
        raise ValueError(f"{field} must be finite")
    return number


def _normalize(row: IndexBar, source: str):
    index_id = row.index_id.strip()
    if not index_id:
        raise ValueError("index_id cannot be empty")
    trade_date = (
        date.fromisoformat(row.trade_date)
        if isinstance(row.trade_date, str)
        else row.trade_date
    )
    if isinstance(trade_date, datetime) or not isinstance(trade_date, date):
        raise ValueError("trade_date must be a date or ISO date string")
    open_price = _number(row.open, "open")
    high_price = _number(row.high, "high")
    low_price = _number(row.low, "low")
    close_price = _number(row.close, "close")
    turnover = _number(row.turnover, "turnover", optional=True)
    if min(open_price, high_price, low_price, close_price) <= 0:
        raise ValueError("OHLC prices must be positive")
    if high_price < max(open_price, close_price, low_price):
        raise ValueError("high must be >= open, close, and low")
    if low_price > min(open_price, close_price, high_price):
        raise ValueError("low must be <= open, close, and high")
    if turnover is not None and turnover < 0:
        raise ValueError("turnover cannot be negative")
    if isinstance(row.volume, bool):
        raise ValueError("volume must be a non-negative integer")
    try:
        volume = int(row.volume)
    except (TypeError, ValueError) as exc:
        raise ValueError("volume must be a non-negative integer") from exc
    if str(volume) != str(row.volume).strip() or volume < 0:
        raise ValueError("volume must be a non-negative integer")
    source_asof = row.source_asof
    if isinstance(source_asof, str):
        source_asof = datetime.fromisoformat(source_asof)
    if source_asof is not None:
        if source_asof.tzinfo is None:
            raise ValueError("source_asof must be timezone-aware")
        source_asof = source_asof.astimezone(UTC).replace(tzinfo=None)
    return (
        index_id, trade_date, open_price, high_price, low_price, close_price,
        volume, turnover, source, source_asof,
    )


def _index_bar_version(
    normalized: tuple,
    batch_id: str,
) -> tuple | None:
    source_asof = normalized[9]
    if source_asof is None:
        return None
    payload = [
        normalized[0],
        normalized[1].isoformat(),
        *(format(value, ".6f") for value in normalized[2:6]),
        str(normalized[6]),
        "" if normalized[7] is None else format(normalized[7], ".4f"),
        normalized[8],
        source_asof.strftime("%Y-%m-%dT%H:%M:%S.%f"),
    ]
    payload_hash = hashlib.sha256("|".join(payload).encode("utf-8")).hexdigest()
    return (*normalized, payload_hash, batch_id)


_INSERT_INDEX_BAR_VERSION = """
INSERT INTO index_daily_bar_versions (
    index_id, trade_date, open, high, low, close, volume, turnover,
    source, source_asof, payload_hash, ingest_batch_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (
    index_id, trade_date, source, source_asof, payload_hash
) DO NOTHING
"""


def import_index_bars(
    connection: duckdb.DuckDBPyConnection,
    rows: Iterable[IndexBar],
    *,
    source: str,
    batch_id: str,
    batch_size: int = 2_000,
) -> int:
    """Atomically upsert bounded index-bar chunks and record the batch outcome."""
    source, batch_id = source.strip(), batch_id.strip()
    if not source or not batch_id:
        raise ValueError("source and batch_id cannot be empty")
    if not 1 <= batch_size <= 20_000:
        raise ValueError("batch_size must be between 1 and 20000")
    started = datetime.now(UTC).replace(tzinfo=None)
    processed = 0
    connection.execute("BEGIN TRANSACTION")
    try:
        existing = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id=?", [batch_id]
        ).fetchone()
        if existing is not None:
            if str(existing[0]) != "failed":
                raise ValueError(f"batch_id already exists: {batch_id}")
            connection.execute("DELETE FROM data_batches WHERE batch_id=?", [batch_id])
        connection.execute(
            """INSERT INTO data_batches
               (batch_id,dataset,source,status,started_at)
               VALUES (?, 'index_daily_bars', ?, 'running', ?)""",
            [batch_id, source, started],
        )
        chunk = {}
        version_chunk = {}
        sql = """
            INSERT INTO index_daily_bars
            (index_id,trade_date,open,high,low,close,volume,turnover,source,source_asof)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(index_id,trade_date) DO UPDATE SET
              open=excluded.open, high=excluded.high, low=excluded.low,
              close=excluded.close, volume=excluded.volume,
              turnover=excluded.turnover, source=excluded.source,
              source_asof=excluded.source_asof, ingested_at=now()
            WHERE index_daily_bars.source_asof IS NULL OR
              (excluded.source_asof IS NOT NULL AND
               excluded.source_asof >= index_daily_bars.source_asof)
        """
        for item in rows:
            values = _normalize(item, source)
            chunk[(values[0], values[1])] = values
            versioned = _index_bar_version(values, batch_id)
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
                execute_bulk_values(connection, sql, _INDEX_BAR_TYPES, list(chunk.values()))
                processed += len(chunk)
                chunk.clear()
            if len(version_chunk) >= batch_size:
                execute_bulk_values(
                    connection,
                    _INSERT_INDEX_BAR_VERSION,
                    _INDEX_BAR_VERSION_TYPES,
                    list(version_chunk.values()),
                )
                version_chunk.clear()
        if chunk:
            execute_bulk_values(connection, sql, _INDEX_BAR_TYPES, list(chunk.values()))
            processed += len(chunk)
        if version_chunk:
            execute_bulk_values(
                connection,
                _INSERT_INDEX_BAR_VERSION,
                _INDEX_BAR_VERSION_TYPES,
                list(version_chunk.values()),
            )
        if not processed:
            raise ValueError("index-bar batch is empty")
        connection.execute(
            """UPDATE data_batches SET status='succeeded',
               finished_at=CURRENT_TIMESTAMP,row_count=? WHERE batch_id=?""",
            [processed, batch_id],
        )
        connection.execute("COMMIT")
        return processed
    except Exception as exc:
        connection.execute("ROLLBACK")
        try:
            connection.execute(
                """INSERT INTO data_batches
                   (batch_id,dataset,source,status,started_at,finished_at,row_count,details_json)
                   VALUES (?, 'index_daily_bars', ?, 'failed', ?, CURRENT_TIMESTAMP, 0, ?)""",
                [batch_id, source, started, json.dumps({"error": str(exc)[:1000]})],
            )
        except duckdb.ConstraintException:
            pass
        raise


def import_index_bars_file(
    connection: duckdb.DuckDBPyConnection,
    file_path: Path | str,
    *,
    source: str,
    batch_id: str,
    batch_size: int = 2_000,
    temp_directory: Path | str | None = None,
) -> int:
    """Stream a normalized CSV/Parquet index file into immutable index history."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".csv", ".parquet", ".pq"}:
        raise ValueError("file_path must reference a .csv or .parquet file")
    if not 1 <= batch_size <= 20_000:
        raise ValueError("batch_size must be between 1 and 20000")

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
            "index_id",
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
                CAST(index_id AS VARCHAR),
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
                    yield IndexBar(
                        index_id=row[0],
                        trade_date=row[1],
                        open=row[2],
                        high=row[3],
                        low=row[4],
                        close=row[5],
                        volume=row[6],
                        turnover=row[7],
                        source_asof=row[8],
                    )

        return import_index_bars(
            connection,
            iter_rows(),
            source=source,
            batch_id=batch_id,
            batch_size=batch_size,
        )
    finally:
        reader.close()
