"""Streaming import of normalized daily bars from local CSV and Parquet files."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import duckdb

from agu.ingestion import DailyBar, IngestionResult, ingest_daily_bars

_REQUIRED_COLUMNS = (
    "instrument_id",
    "trade_date",
    "open",
    "high",
    "low",
    "close",
    "volume",
)


def _validate_default_source_asof(value: datetime | None) -> None:
    if value is not None and value.tzinfo is None:
        raise ValueError("default_source_asof must be timezone-aware")


def _row_source_asof(
    value: datetime | str | None,
    default_source_asof: datetime | None,
    *,
    row_number: int,
) -> datetime | str:
    if value is None or (isinstance(value, str) and not value.strip()):
        if default_source_asof is None:
            raise ValueError(
                f"row {row_number} has no source_asof; provide a source_asof column "
                "or an explicit default_source_asof"
            )
        return default_source_asof
    return value


def iter_daily_bars_csv(
    path: str | Path,
    *,
    default_source_asof: datetime | None = None,
) -> Iterator[DailyBar]:
    """Yield CSV rows without loading the complete file into memory."""
    _validate_default_source_asof(default_source_asof)
    file_path = Path(path)
    with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV file must contain a header row")
        normalized = [name.strip().lower() for name in reader.fieldnames]
        if len(set(normalized)) != len(normalized):
            raise ValueError("CSV column names must be unique")
        missing = sorted(set(_REQUIRED_COLUMNS) - set(normalized))
        if missing:
            raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")
        if "source_asof" not in normalized and default_source_asof is None:
            raise ValueError(
                "CSV must contain source_asof or use an explicit default_source_asof"
            )

        column_map = dict(zip(normalized, reader.fieldnames, strict=True))
        for row_number, row in enumerate(reader, start=2):
            if row is None:
                continue
            source_asof = _row_source_asof(
                row.get(column_map.get("source_asof", "")),
                default_source_asof,
                row_number=row_number,
            )
            yield DailyBar(
                instrument_id=row[column_map["instrument_id"]],
                trade_date=row[column_map["trade_date"]],
                open=row[column_map["open"]],
                high=row[column_map["high"]],
                low=row[column_map["low"]],
                close=row[column_map["close"]],
                volume=row[column_map["volume"]],
                turnover=(
                    row.get(column_map["turnover"])
                    if "turnover" in column_map
                    else None
                ),
                source_asof=source_asof,
            )


def iter_daily_bars_parquet(
    path: str | Path,
    *,
    default_source_asof: datetime | None = None,
    batch_size: int = 5_000,
) -> Iterator[DailyBar]:
    """Stream Parquet row groups through DuckDB without materializing the file."""
    _validate_default_source_asof(default_source_asof)
    if batch_size < 1 or batch_size > 50_000:
        raise ValueError("batch_size must be between 1 and 50000")

    reader = duckdb.connect(":memory:")
    try:
        reader.execute("SET TimeZone = 'UTC'")
        reader.execute("SET memory_limit = '512MB'")
        reader.execute("SET threads = 1")
        description = reader.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]
        ).fetchall()
        available = {str(row[0]).lower(): str(row[0]) for row in description}
        missing = sorted(set(_REQUIRED_COLUMNS) - set(available))
        if missing:
            raise ValueError(
                f"Parquet file is missing required columns: {', '.join(missing)}"
            )
        if "source_asof" not in available and default_source_asof is None:
            raise ValueError(
                "Parquet file must contain source_asof or use an explicit "
                "default_source_asof"
            )

        def column(name: str) -> str:
            actual = available[name]
            return '"' + actual.replace('"', '""') + '"'

        turnover_expr = column("turnover") if "turnover" in available else "NULL"
        source_asof_expr = (
            f"CAST({column('source_asof')} AS VARCHAR)"
            if "source_asof" in available
            else "NULL"
        )
        query = f"""
            SELECT {column("instrument_id")},
                   {column("trade_date")},
                   {column("open")},
                   {column("high")},
                   {column("low")},
                   {column("close")},
                   {column("volume")},
                   {turnover_expr},
                   {source_asof_expr}
            FROM read_parquet(?)
        """
        reader.execute(query, [str(path)])
        row_number = 0
        while rows := reader.fetchmany(batch_size):
            for row in rows:
                row_number += 1
                trade_date = row[1]
                if isinstance(trade_date, datetime):
                    trade_date = trade_date.date()
                volume = row[6]
                if isinstance(volume, float) and volume.is_integer():
                    volume = int(volume)
                source_asof = _row_source_asof(
                    row[8], default_source_asof, row_number=row_number
                )
                yield DailyBar(
                    instrument_id=str(row[0]),
                    trade_date=trade_date,
                    open=row[2],
                    high=row[3],
                    low=row[4],
                    close=row[5],
                    volume=volume,
                    turnover=row[7],
                    source_asof=source_asof,
                )
    finally:
        reader.close()


def ingest_daily_bars_file(
    connection: duckdb.DuckDBPyConnection,
    path: str | Path,
    *,
    source: str,
    batch_id: str,
    batch_size: int = 5_000,
    default_source_asof: datetime | None = None,
) -> IngestionResult:
    """Import a local CSV or Parquet file in bounded, atomic ingestion chunks."""
    file_path = Path(path).expanduser().resolve()
    if not file_path.is_file():
        raise FileNotFoundError(f"daily-bar import file does not exist: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix == ".csv":
        rows = iter_daily_bars_csv(
            file_path, default_source_asof=default_source_asof
        )
    elif suffix in {".parquet", ".pq"}:
        rows = iter_daily_bars_parquet(
            file_path,
            default_source_asof=default_source_asof,
            batch_size=batch_size,
        )
    else:
        raise ValueError("daily-bar import supports only .csv, .parquet, and .pq")

    return ingest_daily_bars(
        connection,
        rows,
        source=source,
        batch_id=batch_id,
        batch_size=batch_size,
    )
