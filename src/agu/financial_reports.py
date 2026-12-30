"""Append-only financial statement versions with publication-time eligibility."""

from __future__ import annotations  # noqa: I001

import dataclasses
import datetime as dt
import decimal as dec
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

import duckdb


STATEMENT_TYPES = {"income", "balance", "cashflow", "indicator"}
PERIOD_BASES = {"quarter", "ytd", "annual"}
ALLOWED_METRICS = {
    "revenue",
    "operating_revenue",
    "operating_profit",
    "net_profit",
    "parent_net_profit",
    "basic_eps",
    "total_assets",
    "total_liabilities",
    "parent_equity",
    "operating_cash_flow",
    "cash_and_equivalents",
    "accounts_receivable",
    "inventory",
    "contract_liabilities",
    "roe_pct",
    "roa_pct",
    "gross_margin_pct",
    "net_margin_pct",
    "debt_to_asset_pct",
}


@dataclasses.dataclass(frozen=True, slots=True)
class FinancialReport:
    instrument_id: str
    statement_type: str
    period_end: dt.date | str
    period_basis: str
    announcement_at: dt.datetime | str
    source_asof: dt.datetime | str
    metrics: dict[str, dec.Decimal | str | int | float | None]
    currency: str = "CNY"


@dataclasses.dataclass(frozen=True, slots=True)
class FinancialReportVersion:
    instrument_id: str
    statement_type: str
    period_end: dt.date
    period_basis: str
    announcement_at: dt.datetime
    currency: str
    metrics: dict[str, dec.Decimal | None]
    source: str
    source_asof: dt.datetime


@dataclasses.dataclass(frozen=True, slots=True)
class FinancialReportHistory:
    source: str
    asof: dt.datetime
    ambiguous_keys: int
    items: tuple[FinancialReportVersion, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class FinancialImportResult:
    batch_id: str
    rows_processed: int
    batch_size: int


def _timestamp(value: dt.datetime | str, field: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone offset")
    return parsed.astimezone(dt.UTC).replace(tzinfo=None)


def _period_date(value: dt.date | str) -> dt.date:
    parsed = dt.date.fromisoformat(value) if isinstance(value, str) else value
    if isinstance(parsed, dt.datetime) or not isinstance(parsed, dt.date):
        raise ValueError("period_end must be a date or ISO date string")
    return parsed


def _normalize_metrics(
    values: dict[str, dec.Decimal | str | int | float | None],
) -> dict[str, str | None]:
    if not isinstance(values, dict) or not values or len(values) > 100:
        raise ValueError("metrics must contain 1 to 100 named numeric values")
    normalized: dict[str, str | None] = {}
    for key, value in values.items():
        if key not in ALLOWED_METRICS:
            raise ValueError(f"unsupported financial metric: {key}")
        if value is None:
            normalized[key] = None
            continue
        if isinstance(value, bool):
            raise ValueError(f"metric {key} must be numeric or null")
        try:
            number = dec.Decimal(str(value))
        except (dec.InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(f"metric {key} must be numeric or null") from exc
        if not number.is_finite():
            raise ValueError(f"metric {key} must be finite")
        normalized[key] = format(number.normalize(), "f")
    return dict(sorted(normalized.items()))


def _normalize_report(
    report: FinancialReport,
    *,
    source: str,
    batch_id: str,
) -> tuple[object, ...]:
    instrument_id = report.instrument_id.strip()
    if not instrument_id or len(instrument_id) > 32:
        raise ValueError("instrument_id must contain 1 to 32 characters")
    if report.statement_type not in STATEMENT_TYPES:
        raise ValueError("statement_type must be income, balance, cashflow, or indicator")
    if report.period_basis not in PERIOD_BASES:
        raise ValueError("period_basis must be quarter, ytd, or annual")
    currency = report.currency.strip().upper()
    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise ValueError("currency must be a three-letter code")
    period_end = _period_date(report.period_end)
    announcement_at = _timestamp(report.announcement_at, "announcement_at")
    source_asof = _timestamp(report.source_asof, "source_asof")
    metrics = _normalize_metrics(report.metrics)
    metrics_json = json.dumps(
        metrics,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    payload = [
        instrument_id,
        report.statement_type,
        period_end.isoformat(),
        report.period_basis,
        announcement_at.isoformat(),
        currency,
        metrics,
        source,
        source_asof.isoformat(),
    ]
    payload_hash = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return (
        instrument_id,
        report.statement_type,
        period_end,
        report.period_basis,
        announcement_at,
        currency,
        metrics_json,
        source,
        source_asof,
        payload_hash,
        batch_id,
    )


_INSERT_FINANCIAL_REPORT = """
INSERT INTO financial_report_versions (
    instrument_id, statement_type, period_end, period_basis, announcement_at,
    currency, metrics_json, source, source_asof, payload_hash, ingest_batch_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (
    instrument_id, statement_type, period_end, source, source_asof, payload_hash
) DO NOTHING
"""


def ingest_financial_reports(
    connection,
    reports: Iterable[FinancialReport],
    *,
    source: str,
    batch_id: str,
    batch_size: int = 1_000,
) -> FinancialImportResult:
    """Validate and append financial-report versions in bounded atomic batches."""
    source = source.strip()
    batch_id = batch_id.strip()
    if not source or len(source) > 100:
        raise ValueError("source must contain 1 to 100 characters")
    if not batch_id:
        raise ValueError("batch_id cannot be empty")
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")

    started_at = dt.datetime.now(dt.UTC).replace(tzinfo=None)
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
            VALUES (?, 'financial_reports', ?, 'running', ?)
            """,
            [batch_id, source, started_at],
        )
        chunk: dict[tuple[object, ...], tuple[object, ...]] = {}
        for report in reports:
            normalized = _normalize_report(
                report,
                source=source,
                batch_id=batch_id,
            )
            key = (
                normalized[0],
                normalized[1],
                normalized[2],
                normalized[7],
                normalized[8],
                normalized[9],
            )
            chunk[key] = normalized
            if len(chunk) >= batch_size:
                connection.executemany(
                    _INSERT_FINANCIAL_REPORT,
                    list(chunk.values()),
                )
                processed += len(chunk)
                chunk.clear()
        if chunk:
            connection.executemany(_INSERT_FINANCIAL_REPORT, list(chunk.values()))
            processed += len(chunk)
        if processed == 0:
            raise ValueError("financial-report batch is empty")
        connection.execute(
            """
            UPDATE data_batches
            SET status='succeeded', finished_at=CURRENT_TIMESTAMP, row_count=?
            WHERE batch_id=?
            """,
            [processed, batch_id],
        )
        connection.execute("COMMIT")
        return FinancialImportResult(batch_id, processed, batch_size)
    except Exception as exc:
        connection.execute("ROLLBACK")
        try:
            connection.execute(
                """
                INSERT INTO data_batches (
                    batch_id, dataset, source, status, started_at, finished_at,
                    row_count, details_json
                ) VALUES (?, 'financial_reports', ?, 'failed', ?, CURRENT_TIMESTAMP, 0, ?)
                """,
                [
                    batch_id,
                    source,
                    started_at,
                    json.dumps({"error": str(exc)[:1000]}, ensure_ascii=False),
                ],
            )
        except Exception:
            pass
        raise


def ingest_financial_reports_file(
    connection,
    file_path: Path | str,
    *,
    source: str,
    batch_id: str,
    batch_size: int = 1_000,
    temp_directory: Path | str | None = None,
) -> FinancialImportResult:
    """Stream normalized CSV/Parquet financial-report rows into immutable history.

    The input schema uses one row per statement/version and a JSON object in
    metrics_json. Required timestamps must include explicit timezone offsets.
    """
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".csv", ".parquet", ".pq"}:
        raise ValueError("file_path must reference a .csv or .parquet file")
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")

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
            "statement_type",
            "period_end",
            "period_basis",
            "announcement_at",
            "source_asof",
            "metrics_json",
        }
        missing = sorted(required - columns)
        if missing:
            raise ValueError(
                "Input file is missing required columns: " + ", ".join(missing)
            )
        currency_expression = (
            "CAST(currency AS VARCHAR)"
            if "currency" in columns
            else "'CNY'::VARCHAR"
        )
        query = f"""
            SELECT
                CAST(instrument_id AS VARCHAR),
                CAST(statement_type AS VARCHAR),
                CAST(period_end AS VARCHAR),
                CAST(period_basis AS VARCHAR),
                CAST(announcement_at AS VARCHAR),
                CAST(source_asof AS VARCHAR),
                {currency_expression},
                CAST(metrics_json AS VARCHAR)
            FROM {reader_function}
        """
        try:
            cursor = reader.execute(query, [str(path)])
        except duckdb.Error as exc:
            raise ValueError(
                "Input file could not be streamed with the expected schema."
            ) from exc

        def iter_reports():
            while True:
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    if row[4] is None or row[5] is None:
                        raise ValueError(
                            "announcement_at and source_asof must be present and timezone-aware"
                        )
                    try:
                        metrics = json.loads(row[7])
                    except (json.JSONDecodeError, TypeError) as exc:
                        raise ValueError("metrics_json must contain a JSON object") from exc
                    if not isinstance(metrics, dict):
                        raise ValueError("metrics_json must contain a JSON object")
                    yield FinancialReport(
                        instrument_id=row[0],
                        statement_type=row[1],
                        period_end=row[2],
                        period_basis=row[3],
                        announcement_at=row[4],
                        source_asof=row[5],
                        metrics=metrics,
                        currency=row[6] or "CNY",
                    )

        return ingest_financial_reports(
            connection,
            iter_reports(),
            source=source,
            batch_id=batch_id,
            batch_size=batch_size,
        )
    finally:
        reader.close()


def query_financial_reports_asof(
    connection,
    *,
    source: str,
    asof: dt.datetime,
    instrument_id: str | None = None,
    statement_type: str | None = None,
    start_period: dt.date | None = None,
    end_period: dt.date | None = None,
    limit: int = 500,
) -> FinancialReportHistory:
    """Select latest source versions published and available by the requested cutoff."""
    source = source.strip()
    if not source or len(source) > 100:
        raise ValueError("source must contain 1 to 100 characters")
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if statement_type is not None and statement_type not in STATEMENT_TYPES:
        raise ValueError("invalid statement_type")
    if start_period is not None and end_period is not None and start_period > end_period:
        raise ValueError("start_period must not be after end_period")
    if instrument_id is not None and (
        not instrument_id.strip() or len(instrument_id) > 32
    ):
        raise ValueError("instrument_id must be a non-empty identifier of at most 32 characters")
    if not 1 <= limit <= 2_000:
        raise ValueError("limit must be between 1 and 2000")

    cutoff = asof.astimezone(dt.UTC).replace(tzinfo=None)
    filters = [
        "source = ?",
        "source_asof <= ?",
        "announcement_at <= ?",
        "ingested_at <= ?",
    ]
    params: list[object] = [source, cutoff, cutoff, cutoff]
    if instrument_id is not None:
        filters.append("instrument_id = ?")
        params.append(instrument_id.strip())
    if statement_type is not None:
        filters.append("statement_type = ?")
        params.append(statement_type)
    if start_period is not None:
        filters.append("period_end >= ?")
        params.append(start_period)
    if end_period is not None:
        filters.append("period_end <= ?")
        params.append(end_period)
    where_clause = " AND ".join(filters)
    base = f"""
        WITH eligible AS (
            SELECT instrument_id, statement_type, period_end, period_basis,
                   announcement_at, currency, metrics_json, source, source_asof,
                   payload_hash
            FROM financial_report_versions
            WHERE {where_clause}
        ),
        latest_timestamp AS (
            SELECT instrument_id, statement_type, period_end,
                   MAX(source_asof) AS latest_asof
            FROM eligible
            GROUP BY instrument_id, statement_type, period_end
        ),
        latest_rows AS (
            SELECT e.*,
                   COUNT(*) OVER (
                       PARTITION BY e.instrument_id, e.statement_type, e.period_end
                   ) AS latest_variants
            FROM eligible e
            JOIN latest_timestamp t
              ON t.instrument_id = e.instrument_id
             AND t.statement_type = e.statement_type
             AND t.period_end = e.period_end
             AND t.latest_asof = e.source_asof
        )
    """
    ambiguous = connection.execute(
        base
        + """
        SELECT COUNT(*) FROM (
            SELECT instrument_id, statement_type, period_end
            FROM latest_rows
            WHERE latest_variants > 1
            GROUP BY instrument_id, statement_type, period_end
        )
        """,
        params,
    ).fetchone()[0]
    rows = connection.execute(
        base
        + """
        SELECT instrument_id, statement_type, period_end, period_basis,
               announcement_at, currency, metrics_json, source, source_asof
        FROM latest_rows
        WHERE latest_variants = 1
        ORDER BY period_end DESC, instrument_id, statement_type
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return FinancialReportHistory(
        source=source,
        asof=asof.astimezone(dt.UTC),
        ambiguous_keys=int(ambiguous),
        items=tuple(
            FinancialReportVersion(
                instrument_id=row[0],
                statement_type=row[1],
                period_end=row[2],
                period_basis=row[3],
                announcement_at=row[4].replace(tzinfo=dt.UTC),
                currency=row[5],
                metrics={
                    key: None if value is None else dec.Decimal(value)
                    for key, value in json.loads(row[6]).items()
                },
                source=row[7],
                source_asof=row[8].replace(tzinfo=dt.UTC),
            )
            for row in rows
        ),
    )
