"""Validated, bounded imports for instrument, calendar, and adjustment reference data."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb

from agu.bulk_sql import execute_bulk_values

_INSTRUMENT_TYPES = (
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "DATE",
    "DATE",
    "VARCHAR",
    "TIMESTAMP",
    "VARCHAR",
)
_INSTRUMENT_VERSION_TYPES = (
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "DATE",
    "DATE",
    "VARCHAR",
    "VARCHAR",
    "TIMESTAMP",
    "VARCHAR",
)
_CALENDAR_TYPES = ("VARCHAR", "DATE", "BOOLEAN", "DATE", "TIMESTAMP", "VARCHAR")
_CALENDAR_VERSION_TYPES = (
    "VARCHAR",
    "DATE",
    "BOOLEAN",
    "DATE",
    "VARCHAR",
    "TIMESTAMP",
    "VARCHAR",
)
_ADJUSTMENT_TYPES = ("VARCHAR", "DATE", "DECIMAL(24, 12)", "TIMESTAMP", "VARCHAR")
_ADJUSTMENT_VERSION_TYPES = (
    "VARCHAR",
    "DATE",
    "DECIMAL(24, 12)",
    "VARCHAR",
    "TIMESTAMP",
    "VARCHAR",
)
_CLASSIFICATION_TYPES = (
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "VARCHAR",
    "DATE",
    "DATE",
    "DATE",
    "TIMESTAMP",
    "VARCHAR",
)


@dataclass(frozen=True, slots=True)
class Instrument:
    instrument_id: str
    symbol: str
    exchange: str
    name: str
    instrument_type: str
    status: str
    source_asof: datetime | None = None
    list_date: date | None = None
    delist_date: date | None = None


@dataclass(frozen=True, slots=True)
class InstrumentClassification:
    instrument_id: str
    exchange: str
    board: str
    security_status: str
    effective_from: date
    source_asof: datetime
    listing_date: date | None = None
    effective_to: date | None = None


@dataclass(frozen=True, slots=True)
class TradingSession:
    exchange: str
    trade_date: date
    is_open: bool
    previous_trade_date: date | None = None
    source_asof: datetime | None = None


@dataclass(frozen=True, slots=True)
class AdjustmentFactor:
    instrument_id: str
    trade_date: date
    adj_factor: Decimal | str | int | float
    source_asof: datetime | None = None


@dataclass(frozen=True, slots=True)
class ReferenceImportResult:
    batch_id: str
    dataset: str
    rows_processed: int


def _timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _factor(value: Decimal | str | int | float) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("adj_factor must be a valid decimal") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError("adj_factor must be finite and greater than zero")
    return result


def _validate_instrument(row: Instrument) -> tuple[object, ...]:
    required = (
        row.instrument_id,
        row.symbol,
        row.exchange,
        row.name,
        row.instrument_type,
        row.status,
    )
    if any(not value.strip() for value in required):
        raise ValueError("instrument fields cannot be empty")
    if row.list_date and row.delist_date and row.list_date > row.delist_date:
        raise ValueError("list_date cannot be after delist_date")
    if row.source_asof is not None and row.source_asof.tzinfo is None:
        raise ValueError("instrument source_asof must be timezone-aware")
    return (
        row.instrument_id.strip(),
        row.symbol.strip(),
        row.exchange.strip(),
        row.name.strip(),
        row.instrument_type.strip(),
        row.list_date,
        row.delist_date,
        row.status.strip(),
        _timestamp(row.source_asof),
    )


def _import_batch[T](
    connection: duckdb.DuckDBPyConnection,
    rows: Iterable[T],
    *,
    source: str,
    batch_id: str,
    dataset: str,
    batch_size: int,
    normalize: Callable[[T], tuple[object, ...]],
    sql: str,
    key_builder: Callable[[tuple[object, ...]], tuple[object, ...]] | None = None,
    version_sql: str | None = None,
    version_builder: (
        Callable[[tuple[object, ...], str], tuple[object, ...] | None] | None
    ) = None,
    column_types: tuple[str, ...],
    version_column_types: tuple[str, ...] | None = None,
) -> ReferenceImportResult:
    source, batch_id = source.strip(), batch_id.strip()
    if not source or not batch_id:
        raise ValueError("source and batch_id cannot be empty")
    if (version_sql is None) != (version_builder is None):
        raise ValueError("version_sql and version_builder must be supplied together")
    if not 1 <= batch_size <= 50_000:
        raise ValueError("batch_size must be between 1 and 50000")
    started = datetime.now(UTC).replace(tzinfo=None)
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
            VALUES (?, ?, ?, 'running', ?)
            """,
            [batch_id, dataset, source, started],
        )
        chunk: dict[tuple[object, ...], tuple[object, ...]] = {}
        version_chunk: dict[tuple[object, ...], tuple[object, ...]] = {}
        for item in rows:
            values = normalize(item)
            if version_sql is not None and version_builder is not None:
                version_values = version_builder(values, source)
                if version_values is not None:
                    version_chunk[version_values] = version_values
                    if len(version_chunk) >= batch_size:
                        assert version_column_types is not None
                        execute_bulk_values(
                            connection,
                            version_sql,
                            version_column_types,
                            list(version_chunk.values()),
                        )
                        version_chunk.clear()
            if key_builder:
                key = key_builder(values)
            else:
                key = (values[0],) if dataset == "instrument_master" else tuple(values[:2])
            chunk[key] = values
            if len(chunk) >= batch_size:
                execute_bulk_values(
                    connection,
                    sql,
                    column_types,
                    [(*value, source) for value in chunk.values()],
                )
                processed += len(chunk)
                chunk.clear()
        if chunk:
            execute_bulk_values(
                connection,
                sql,
                column_types,
                [(*value, source) for value in chunk.values()],
            )
            processed += len(chunk)
        if version_chunk and version_sql is not None:
            assert version_column_types is not None
            execute_bulk_values(
                connection,
                version_sql,
                version_column_types,
                list(version_chunk.values()),
            )
        if processed == 0:
            raise ValueError(f"{dataset} batch is empty")
        connection.execute(
            """
            UPDATE data_batches
            SET status='succeeded', finished_at=CURRENT_TIMESTAMP, row_count=?
            WHERE batch_id=?
            """,
            [processed, batch_id],
        )
        connection.execute("COMMIT")
        return ReferenceImportResult(batch_id, dataset, processed)
    except Exception as exc:
        connection.execute("ROLLBACK")
        try:
            connection.execute(
                """
                INSERT INTO data_batches
                (batch_id, dataset, source, status, started_at, finished_at,
                 row_count, details_json)
                VALUES (?, ?, ?, 'failed', ?, CURRENT_TIMESTAMP, 0, ?)
                """,
                [
                    batch_id,
                    dataset,
                    source,
                    started,
                    json.dumps({"error": str(exc)[:1000]}, ensure_ascii=False),
                ],
            )
        except duckdb.ConstraintException:
            pass
        raise


def _calendar_values(row: TradingSession) -> tuple[object, ...]:
    if not row.exchange.strip():
        raise ValueError("exchange cannot be empty")
    if row.source_asof is not None and row.source_asof.tzinfo is None:
        raise ValueError("calendar source_asof must be timezone-aware")
    return (
        row.exchange.strip(),
        row.trade_date,
        row.is_open,
        row.previous_trade_date,
        _timestamp(row.source_asof),
    )


def _adjustment_values(row: AdjustmentFactor) -> tuple[object, ...]:
    if not row.instrument_id.strip():
        raise ValueError("instrument_id cannot be empty")
    if row.source_asof is not None and row.source_asof.tzinfo is None:
        raise ValueError("adjustment source_asof must be timezone-aware")
    return (
        row.instrument_id.strip(),
        row.trade_date,
        _factor(row.adj_factor),
        _timestamp(row.source_asof),
    )


def _instrument_version_values(
    values: tuple[object, ...], source: str
) -> tuple[object, ...] | None:
    source_asof = values[8]
    if source_asof is None:
        return None
    payload = [
        value.isoformat() if isinstance(value, (date, datetime)) else value
        for value in values
    ]
    payload.append(source)
    payload_hash = hashlib.sha256(
        json.dumps(
            payload, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()
    return (*values[:8], source, source_asof, payload_hash)


_INSTRUMENT_VERSION_SQL = """
    INSERT INTO instrument_master_versions (
        instrument_id, symbol, exchange, name, instrument_type,
        list_date, delist_date, status, source, source_asof, payload_hash
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT DO NOTHING
"""


def import_instruments(connection, rows, *, source, batch_id, batch_size=5_000):
    sql = """
        INSERT INTO instrument_master
        (instrument_id, symbol, exchange, name, instrument_type, list_date,
         delist_date, status, source_asof, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(instrument_id) DO UPDATE SET
          symbol=excluded.symbol,
          exchange=excluded.exchange,
          name=excluded.name,
          instrument_type=excluded.instrument_type,
          list_date=excluded.list_date,
          delist_date=excluded.delist_date,
          status=excluded.status,
          source_asof=excluded.source_asof,
          source=excluded.source
        WHERE instrument_master.source_asof IS NULL OR
          (excluded.source_asof IS NOT NULL AND
           excluded.source_asof >= instrument_master.source_asof)
    """
    return _import_batch(
        connection,
        rows,
        source=source,
        batch_id=batch_id,
        dataset="instrument_master",
        batch_size=batch_size,
        normalize=_validate_instrument,
        sql=sql,
        version_sql=_INSTRUMENT_VERSION_SQL,
        version_builder=_instrument_version_values,
        column_types=_INSTRUMENT_TYPES,
        version_column_types=_INSTRUMENT_VERSION_TYPES,
    )


def _calendar_version_values(
    values: tuple[object, ...], source: str
) -> tuple[object, ...] | None:
    source_asof = values[4]
    if source_asof is None:
        return None
    payload = [
        value.isoformat() if isinstance(value, (date, datetime)) else value
        for value in values
    ]
    payload.append(source)
    payload_hash = hashlib.sha256(
        json.dumps(
            payload, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()
    return (*values[:4], source, source_asof, payload_hash)


_CALENDAR_VERSION_SQL = """
    INSERT INTO trade_calendar_versions (
        exchange, trade_date, is_open, previous_trade_date,
        source, source_asof, payload_hash
    ) VALUES (?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT DO NOTHING
"""


def import_trading_calendar(connection, rows, *, source, batch_id, batch_size=5_000):
    sql = """
        INSERT INTO trade_calendar
        (exchange, trade_date, is_open, previous_trade_date, source_asof, source)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(exchange, trade_date) DO UPDATE SET
          is_open=excluded.is_open,
          previous_trade_date=excluded.previous_trade_date,
          source_asof=excluded.source_asof,
          source=excluded.source
        WHERE trade_calendar.source_asof IS NULL OR
          (excluded.source_asof IS NOT NULL AND
           excluded.source_asof >= trade_calendar.source_asof)
    """
    return _import_batch(
        connection,
        rows,
        source=source,
        batch_id=batch_id,
        dataset="trade_calendar",
        batch_size=batch_size,
        normalize=_calendar_values,
        sql=sql,
        version_sql=_CALENDAR_VERSION_SQL,
        version_builder=_calendar_version_values,
        column_types=_CALENDAR_TYPES,
        version_column_types=_CALENDAR_VERSION_TYPES,
    )


def _adjustment_version_values(values, source):
    source_asof = values[3]
    if source_asof is None:
        return None
    payload = [values[0], values[1].isoformat(), format(values[2], ".12f")]
    payload_hash = hashlib.sha256("|".join(payload).encode("utf-8")).hexdigest()
    return (*values[:3], source, source_asof, payload_hash)


_ADJUSTMENT_VERSION_SQL = """
    INSERT INTO adjustment_factor_versions (
        instrument_id, trade_date, adj_factor, source, source_asof, payload_hash
    ) VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT DO NOTHING
"""


def import_adjustment_factors(connection, rows, *, source, batch_id, batch_size=5_000):
    sql = """
        INSERT INTO adjustment_factors
        (instrument_id, trade_date, adj_factor, source_asof, source)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(instrument_id, trade_date) DO UPDATE SET
          adj_factor=excluded.adj_factor,
          source_asof=excluded.source_asof,
          source=excluded.source
        WHERE adjustment_factors.source_asof IS NULL OR
          (excluded.source_asof IS NOT NULL AND
           excluded.source_asof >= adjustment_factors.source_asof)
    """
    return _import_batch(
        connection, rows, source=source, batch_id=batch_id,
        dataset="adjustment_factors", batch_size=batch_size,
        normalize=_adjustment_values, sql=sql,
        version_sql=_ADJUSTMENT_VERSION_SQL,
        version_builder=_adjustment_version_values,
        column_types=_ADJUSTMENT_TYPES,
        version_column_types=_ADJUSTMENT_VERSION_TYPES,
    )


def _classification_values(row: InstrumentClassification) -> tuple[object, ...]:
    required = (
        row.instrument_id,
        row.exchange,
        row.board,
        row.security_status,
    )
    if any(not value.strip() for value in required):
        raise ValueError("classification fields cannot be empty")
    if row.effective_to is not None and row.effective_to < row.effective_from:
        raise ValueError("effective_to cannot precede effective_from")
    if row.listing_date is not None and row.listing_date > row.effective_from:
        raise ValueError("listing_date cannot be after effective_from")
    if row.source_asof is None or row.source_asof.tzinfo is None:
        raise ValueError("classification source_asof must be timezone-aware")
    return (
        row.instrument_id.strip(),
        row.exchange.strip(),
        row.board.strip().upper(),
        row.security_status.strip().upper(),
        row.listing_date,
        row.effective_from,
        row.effective_to,
        _timestamp(row.source_asof),
    )


def import_instrument_classifications(
    connection,
    rows,
    *,
    source,
    batch_id,
    batch_size=5_000,
):
    sql = """
        INSERT INTO instrument_classifications
        (instrument_id, exchange, board, security_status, listing_date,
         effective_from, effective_to, source_asof, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
    """
    return _import_batch(
        connection,
        rows,
        source=source,
        batch_id=batch_id,
        dataset="instrument_classifications",
        batch_size=batch_size,
        normalize=_classification_values,
        sql=sql,
        key_builder=lambda values: (values[0], values[5], values[7]),
        column_types=_CLASSIFICATION_TYPES,
    )



def _file_date(value: str | None, field: str) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date") from exc


def _required_file_date(value: str | None, field: str) -> date:
    parsed = _file_date(value, field)
    if parsed is None:
        raise ValueError(f"{field} cannot be empty")
    return parsed


def _file_text(value: str | None, field: str) -> str:
    if value is None or not value.strip():
        raise ValueError(f"{field} cannot be empty")
    return value.strip()


def _file_timestamp(value: str | None, field: str) -> datetime | None:
    if value is None or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO timestamp") from exc


def _file_bool(value: str | None, field: str) -> bool:
    if value is None:
        raise ValueError(f"{field} cannot be empty")
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes", "y"}:
        return True
    if normalized in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"{field} must be true/false or 1/0")


def import_reference_data_file(
    connection: duckdb.DuckDBPyConnection,
    file_path: Path | str,
    *,
    dataset: str,
    source: str,
    batch_id: str,
    batch_size: int = 5_000,
    temp_directory: Path | str | None = None,
) -> ReferenceImportResult:
    """Stream one normalized reference-data dataset from CSV or Parquet."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".csv", ".parquet", ".pq"}:
        raise ValueError("file_path must reference a .csv or .parquet file")
    if dataset not in {
        "instrument_master",
        "trade_calendar",
        "adjustment_factors",
        "instrument_classifications",
    }:
        raise ValueError("unsupported reference dataset")
    if not 1 <= batch_size <= 50_000:
        raise ValueError("batch_size must be between 1 and 50000")

    schemas = {
        "instrument_master": (
            ("instrument_id", "symbol", "exchange", "name", "instrument_type", "status"),
            ("list_date", "delist_date", "source_asof"),
        ),
        "trade_calendar": (
            ("exchange", "trade_date", "is_open"),
            ("previous_trade_date", "source_asof"),
        ),
        "adjustment_factors": (
            ("instrument_id", "trade_date", "adj_factor"),
            ("source_asof",),
        ),
        "instrument_classifications": (
            (
                "instrument_id",
                "exchange",
                "board",
                "security_status",
                "effective_from",
                "source_asof",
            ),
            ("listing_date", "effective_to"),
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
                    if dataset == "instrument_master":
                        yield Instrument(
                            instrument_id=_file_text(values["instrument_id"], "instrument_id"),
                            symbol=_file_text(values["symbol"], "symbol"),
                            exchange=_file_text(values["exchange"], "exchange"),
                            name=_file_text(values["name"], "name"),
                            instrument_type=_file_text(
                                values["instrument_type"], "instrument_type"
                            ),
                            status=_file_text(values["status"], "status"),
                            source_asof=_file_timestamp(values["source_asof"], "source_asof"),
                            list_date=_file_date(values["list_date"], "list_date"),
                            delist_date=_file_date(values["delist_date"], "delist_date"),
                        )
                    elif dataset == "trade_calendar":
                        yield TradingSession(
                            exchange=_file_text(values["exchange"], "exchange"),
                            trade_date=_required_file_date(values["trade_date"], "trade_date"),
                            is_open=_file_bool(values["is_open"], "is_open"),
                            previous_trade_date=_file_date(
                                values["previous_trade_date"], "previous_trade_date"
                            ),
                            source_asof=_file_timestamp(values["source_asof"], "source_asof"),
                        )
                    elif dataset == "adjustment_factors":
                        yield AdjustmentFactor(
                            instrument_id=_file_text(values["instrument_id"], "instrument_id"),
                            trade_date=_required_file_date(values["trade_date"], "trade_date"),
                            adj_factor=values["adj_factor"],
                            source_asof=_file_timestamp(values["source_asof"], "source_asof"),
                        )
                    else:
                        yield InstrumentClassification(
                            instrument_id=_file_text(values["instrument_id"], "instrument_id"),
                            exchange=_file_text(values["exchange"], "exchange"),
                            board=_file_text(values["board"], "board"),
                            security_status=_file_text(
                                values["security_status"], "security_status"
                            ),
                            effective_from=_required_file_date(
                                values["effective_from"], "effective_from"
                            ),
                            source_asof=_file_timestamp(values["source_asof"], "source_asof"),
                            listing_date=_file_date(values["listing_date"], "listing_date"),
                            effective_to=_file_date(values["effective_to"], "effective_to"),
                        )

        importers = {
            "instrument_master": import_instruments,
            "trade_calendar": import_trading_calendar,
            "adjustment_factors": import_adjustment_factors,
            "instrument_classifications": import_instrument_classifications,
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
