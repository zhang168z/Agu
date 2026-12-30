"""Sector reference, effective-dated membership, and daily bar imports."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb


@dataclass(frozen=True, slots=True)
class Sector:
    sector_id: str
    sector_name: str
    sector_type: str
    source_asof: datetime | None = None


@dataclass(frozen=True, slots=True)
class SectorMembership:
    sector_id: str
    instrument_id: str
    effective_from: date
    effective_to: date | None = None
    source_asof: datetime | None = None


@dataclass(frozen=True, slots=True)
class SectorBar:
    sector_id: str
    trade_date: date | str
    open: Decimal | str | int | float
    high: Decimal | str | int | float
    low: Decimal | str | int | float
    close: Decimal | str | int | float
    volume: int | str
    turnover: Decimal | str | int | float | None = None
    source_asof: datetime | None = None


def _timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("source_asof must be timezone-aware")
    return value.astimezone(UTC).replace(tzinfo=None)


def _version_payload(values: tuple, *, bar: bool = False) -> str:
    if bar:
        payload = [
            str(values[0]), values[1].isoformat(),
            *(format(value, ".6f") for value in values[2:6]),
            str(values[6]),
            "" if values[7] is None else format(values[7], ".4f"),
        ]
    else:
        payload = [
            value.isoformat() if isinstance(value, (date, datetime)) else str(value)
            for value in values
        ]
    return hashlib.sha256("|".join(payload).encode("utf-8")).hexdigest()


def _decimal(value, field: str, *, optional: bool = False):
    if value is None and optional:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a valid decimal") from exc
    if not result.is_finite():
        raise ValueError(f"{field} must be finite")
    return result


def _sector(row: Sector):
    values = (row.sector_id, row.sector_name, row.sector_type)
    if any(not value.strip() for value in values):
        raise ValueError("sector fields cannot be empty")
    return (
        row.sector_id.strip(),
        row.sector_name.strip(),
        row.sector_type.strip(),
        _timestamp(row.source_asof),
    )


def _membership(row: SectorMembership):
    if not row.sector_id.strip() or not row.instrument_id.strip():
        raise ValueError("sector_id and instrument_id cannot be empty")
    if row.effective_to is not None and row.effective_to < row.effective_from:
        raise ValueError("effective_to cannot be before effective_from")
    return (
        row.sector_id.strip(), row.instrument_id.strip(), row.effective_from,
        row.effective_to, _timestamp(row.source_asof),
    )


def _bar(row: SectorBar):
    if not row.sector_id.strip():
        raise ValueError("sector_id cannot be empty")
    trade_date = (
        date.fromisoformat(row.trade_date)
        if isinstance(row.trade_date, str)
        else row.trade_date
    )
    if isinstance(trade_date, datetime) or not isinstance(trade_date, date):
        raise ValueError("trade_date must be a date or ISO date string")
    open_price = _decimal(row.open, "open")
    high_price = _decimal(row.high, "high")
    low_price = _decimal(row.low, "low")
    close_price = _decimal(row.close, "close")
    turnover = _decimal(row.turnover, "turnover", optional=True)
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
    volume = int(row.volume)
    if str(volume) != str(row.volume).strip() or volume < 0:
        raise ValueError("volume must be a non-negative integer")
    return (
        row.sector_id.strip(), trade_date, open_price, high_price, low_price,
        close_price, volume, turnover, _timestamp(row.source_asof),
    )


def _import(
    connection: duckdb.DuckDBPyConnection,
    rows: Iterable,
    *,
    source: str,
    batch_id: str,
    dataset: str,
    batch_size: int,
    normalize: Callable,
    key_size: int,
    sql: str,
    version_sql: str | None = None,
    version_builder: Callable | None = None,
) -> int:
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
               VALUES (?, ?, ?, 'running', ?)""",
            [batch_id, dataset, source, started],
        )
        chunk = {}
        version_chunk = {}
        for row in rows:
            values = normalize(row)
            if version_sql is not None and version_builder is not None:
                version_values = version_builder(values, source, batch_id)
                if version_values is not None:
                    version_chunk[version_values] = version_values
            chunk[tuple(values[:key_size])] = values
            if len(chunk) >= batch_size:
                connection.executemany(sql, [(*v, source) for v in chunk.values()])
                processed += len(chunk)
                chunk.clear()
            if len(version_chunk) >= batch_size:
                connection.executemany(version_sql, list(version_chunk.values()))
                version_chunk.clear()
        if chunk:
            connection.executemany(sql, [(*v, source) for v in chunk.values()])
            processed += len(chunk)
        if version_chunk and version_sql is not None:
            connection.executemany(version_sql, list(version_chunk.values()))
        if not processed:
            raise ValueError(f"{dataset} batch is empty")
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
                   VALUES (?, ?, ?, 'failed', ?, CURRENT_TIMESTAMP, 0, ?)""",
                [batch_id, dataset, source, started, json.dumps({"error": str(exc)[:1000]})],
            )
        except duckdb.ConstraintException:
            pass
        raise


def _sector_version(values, source, batch_id):
    if values[3] is None:
        return None
    return (*values[:3], source, values[3], _version_payload(values[:3]), batch_id)


def _membership_version(values, source, batch_id):
    if values[4] is None:
        return None
    return (*values[:4], source, values[4], _version_payload(values[:4]), batch_id)


def _bar_version(values, source, batch_id):
    if values[8] is None:
        return None
    return (*values[:8], source, values[8], _version_payload(values[:8], bar=True), batch_id)


_SECTOR_VERSION_SQL = """
    INSERT INTO sector_master_versions
    (sector_id, sector_name, sector_type, source, source_asof, payload_hash, ingest_batch_id)
    VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
"""
_MEMBERSHIP_VERSION_SQL = """
    INSERT INTO sector_membership_versions
    (sector_id, instrument_id, effective_from, effective_to, source, source_asof,
     payload_hash, ingest_batch_id)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
"""
_SECTOR_BAR_VERSION_SQL = """
    INSERT INTO sector_daily_bar_versions
    (sector_id, trade_date, open, high, low, close, volume, turnover, source,
     source_asof, payload_hash, ingest_batch_id)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
"""


def import_sectors(connection, rows, *, source, batch_id, batch_size=2_000):
    sql = """
        INSERT INTO sector_master
        (sector_id,sector_name,sector_type,source_asof,source)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(sector_id) DO UPDATE SET
          sector_name=excluded.sector_name, sector_type=excluded.sector_type,
          source_asof=excluded.source_asof, source=excluded.source,
          ingested_at=now()
        WHERE sector_master.source_asof IS NULL OR
          (excluded.source_asof IS NOT NULL AND excluded.source_asof >= sector_master.source_asof)
    """
    return _import(connection, rows, source=source, batch_id=batch_id,
                   dataset="sector_master", batch_size=batch_size,
                   normalize=_sector, key_size=1, sql=sql,
                   version_sql=_SECTOR_VERSION_SQL,
                   version_builder=_sector_version)


def import_sector_memberships(connection, rows, *, source, batch_id, batch_size=5_000):
    sql = """
        INSERT INTO sector_membership
        (sector_id,instrument_id,effective_from,effective_to,source_asof,source)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(sector_id,instrument_id,effective_from) DO UPDATE SET
          effective_to=excluded.effective_to, source_asof=excluded.source_asof,
          source=excluded.source, ingested_at=now()
        WHERE sector_membership.source_asof IS NULL OR
          (excluded.source_asof IS NOT NULL AND
           excluded.source_asof >= sector_membership.source_asof)
    """
    return _import(connection, rows, source=source, batch_id=batch_id,
                   dataset="sector_membership", batch_size=batch_size,
                   normalize=_membership, key_size=3, sql=sql,
                   version_sql=_MEMBERSHIP_VERSION_SQL,
                   version_builder=_membership_version)


def import_sector_bars(connection, rows, *, source, batch_id, batch_size=2_000):
    sql = """
        INSERT INTO sector_daily_bars
        (sector_id,trade_date,open,high,low,close,volume,turnover,source_asof,source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(sector_id,trade_date) DO UPDATE SET
          open=excluded.open, high=excluded.high, low=excluded.low,
          close=excluded.close, volume=excluded.volume, turnover=excluded.turnover,
          source_asof=excluded.source_asof, source=excluded.source,
          ingested_at=now()
        WHERE sector_daily_bars.source_asof IS NULL OR
          (excluded.source_asof IS NOT NULL AND
           excluded.source_asof >= sector_daily_bars.source_asof)
    """
    return _import(connection, rows, source=source, batch_id=batch_id,
                   dataset="sector_daily_bars", batch_size=batch_size,
                   normalize=_bar, key_size=2, sql=sql,
                   version_sql=_SECTOR_BAR_VERSION_SQL,
                   version_builder=_bar_version)


def _file_text(value: str | None, field: str) -> str:
    if value is None or not value.strip():
        raise ValueError(f"{field} cannot be empty")
    return value.strip()


def _file_date(value: str | None, field: str, *, required: bool = True) -> date | None:
    if value is None or not value.strip():
        if required:
            raise ValueError(f"{field} cannot be empty")
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date") from exc


def _file_timestamp(value: str | None, field: str) -> datetime:
    if value is None or not value.strip():
        raise ValueError(f"{field} is required")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must be timezone-aware")
    return parsed


def import_sector_data_file(
    connection: duckdb.DuckDBPyConnection,
    file_path: Path | str,
    *,
    dataset: str,
    source: str,
    batch_id: str,
    batch_size: int = 2_000,
    temp_directory: Path | str | None = None,
) -> int:
    """Stream sector master, membership, or sector daily bars from CSV/Parquet."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".csv", ".parquet", ".pq"}:
        raise ValueError("file_path must reference a .csv or .parquet file")
    if dataset not in {"sector_master", "sector_membership", "sector_daily_bars"}:
        raise ValueError("unsupported sector dataset")
    if not 1 <= batch_size <= 20_000:
        raise ValueError("batch_size must be between 1 and 20000")

    schemas = {
        "sector_master": (
            ("sector_id", "sector_name", "sector_type", "source_asof"),
            (),
        ),
        "sector_membership": (
            ("sector_id", "instrument_id", "effective_from", "source_asof"),
            ("effective_to",),
        ),
        "sector_daily_bars": (
            (
                "sector_id",
                "trade_date",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "source_asof",
            ),
            ("turnover",),
        ),
    }
    required, optional = schemas[dataset]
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
        missing = sorted(set(required) - columns)
        if missing:
            raise ValueError(
                "Input file is missing required columns: " + ", ".join(missing)
            )
        selected = [*required, *optional]
        expressions = [
            f"CAST({name} AS VARCHAR)" if name in columns else "NULL::VARCHAR"
            for name in selected
        ]
        query = f"SELECT {', '.join(expressions)} FROM {reader_function}"
        try:
            cursor = reader.execute(query, [str(path)])
        except duckdb.Error as exc:
            raise ValueError(
                "Input file could not be streamed with the expected schema."
            ) from exc

        def iter_rows():
            while True:
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    break
                for raw in batch:
                    values = dict(zip(selected, raw, strict=True))
                    source_asof = _file_timestamp(values["source_asof"], "source_asof")
                    if dataset == "sector_master":
                        yield Sector(
                            sector_id=_file_text(values["sector_id"], "sector_id"),
                            sector_name=_file_text(values["sector_name"], "sector_name"),
                            sector_type=_file_text(values["sector_type"], "sector_type"),
                            source_asof=source_asof,
                        )
                    elif dataset == "sector_membership":
                        yield SectorMembership(
                            sector_id=_file_text(values["sector_id"], "sector_id"),
                            instrument_id=_file_text(values["instrument_id"], "instrument_id"),
                            effective_from=_file_date(values["effective_from"], "effective_from"),
                            effective_to=_file_date(
                                values["effective_to"], "effective_to", required=False
                            ),
                            source_asof=source_asof,
                        )
                    else:
                        yield SectorBar(
                            sector_id=_file_text(values["sector_id"], "sector_id"),
                            trade_date=_file_date(values["trade_date"], "trade_date"),
                            open=values["open"],
                            high=values["high"],
                            low=values["low"],
                            close=values["close"],
                            volume=values["volume"],
                            turnover=values["turnover"],
                            source_asof=source_asof,
                        )

        importers = {
            "sector_master": import_sectors,
            "sector_membership": import_sector_memberships,
            "sector_daily_bars": import_sector_bars,
        }
        return importers[dataset](
            connection,
            iter_rows(),
            source=source,
            batch_id=batch_id,
            batch_size=batch_size,
        )
    finally:
        reader.close()
