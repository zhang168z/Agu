"""Atomic, bounded Parquet archival for daily bars."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import duckdb


def archive_daily_bars(
    connection: duckdb.DuckDBPyConnection,
    destination: Path,
    *,
    start_date: date,
    end_date: date,
) -> int:
    """Export a bounded date range to one compressed Parquet file, then atomically publish it."""
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    count = int(connection.execute(
        "SELECT COUNT(*) FROM daily_bars WHERE trade_date BETWEEN ? AND ?",
        [start_date, end_date],
    ).fetchone()[0])
    if count == 0:
        raise ValueError("No daily bars found in the requested date range")
    destination = destination.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.stem}.{uuid4().hex}.tmp.parquet")
    try:
        escaped_path = str(temporary).replace("'", "''")
        connection.execute(
            f"""COPY (
                 SELECT instrument_id,trade_date,open,high,low,close,volume,turnover,
                        source,source_asof,ingest_batch_id
                 FROM daily_bars WHERE trade_date BETWEEN ? AND ?
                 ORDER BY trade_date,instrument_id
               ) TO '{escaped_path}' (FORMAT PARQUET, COMPRESSION ZSTD)""",
            [start_date, end_date],
        )
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    return count


def query_daily_bar_archive(
    connection: duckdb.DuckDBPyConnection,
    archive_path: Path,
    *,
    instrument_id: str,
    limit: int = 500,
):
    """Read only the requested columns/rows from an existing Parquet archive."""
    if not 1 <= limit <= 5_000:
        raise ValueError("limit must be between 1 and 5000")
    path = archive_path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    return connection.execute(
        """SELECT instrument_id,trade_date,open,high,low,close,volume,turnover,
                  source,source_asof
           FROM read_parquet(?) WHERE instrument_id=?
           ORDER BY trade_date DESC LIMIT ?""",
        [str(path), instrument_id, limit],
    ).fetchall()
