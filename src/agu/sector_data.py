"""Sector reference, effective-dated membership, and daily bar imports."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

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
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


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
        if connection.execute(
            "SELECT 1 FROM data_batches WHERE batch_id=?", [batch_id]
        ).fetchone():
            raise ValueError(f"batch_id already exists: {batch_id}")
        connection.execute(
            """INSERT INTO data_batches
               (batch_id,dataset,source,status,started_at)
               VALUES (?, ?, ?, 'running', ?)""",
            [batch_id, dataset, source, started],
        )
        chunk = {}
        for row in rows:
            values = normalize(row)
            chunk[tuple(values[:key_size])] = values
            if len(chunk) >= batch_size:
                connection.executemany(sql, [(*v, source) for v in chunk.values()])
                processed += len(chunk)
                chunk.clear()
        if chunk:
            connection.executemany(sql, [(*v, source) for v in chunk.values()])
            processed += len(chunk)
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
                   normalize=_sector, key_size=1, sql=sql)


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
                   normalize=_membership, key_size=3, sql=sql)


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
                   normalize=_bar, key_size=2, sql=sql)
