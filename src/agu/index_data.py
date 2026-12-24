"""Validated and bounded import of broad-market index daily bars."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import duckdb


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
    source_asof: datetime | None = None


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
        *(format(value.normalize(), "f") for value in normalized[2:6]),
        normalized[6],
        None if normalized[7] is None else format(normalized[7].normalize(), "f"),
        normalized[8],
        source_asof.isoformat(),
    ]
    payload_hash = hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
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
        if connection.execute(
            "SELECT 1 FROM data_batches WHERE batch_id=?", [batch_id]
        ).fetchone():
            raise ValueError(f"batch_id already exists: {batch_id}")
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
                connection.executemany(sql, list(chunk.values()))
                processed += len(chunk)
                chunk.clear()
            if len(version_chunk) >= batch_size:
                connection.executemany(
                    _INSERT_INDEX_BAR_VERSION,
                    list(version_chunk.values()),
                )
                version_chunk.clear()
        if chunk:
            connection.executemany(sql, list(chunk.values()))
            processed += len(chunk)
        if version_chunk:
            connection.executemany(
                _INSERT_INDEX_BAR_VERSION,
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
