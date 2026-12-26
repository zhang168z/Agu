import csv
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from agu.config import Settings
from agu.financial_reports import (
    ingest_financial_reports_file,
    query_financial_reports_asof,
)
from agu.storage import initialize_database


def _connection(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    return initialize_database(settings)


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = [
        "instrument_id",
        "statement_type",
        "period_end",
        "period_basis",
        "announcement_at",
        "source_asof",
        "currency",
        "metrics_json",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_csv_financial_report_import_streams_with_batch_size_one(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "reports.csv"
    _write_csv(
        file_path,
        [
            {
                "instrument_id": "600000.SH",
                "statement_type": "income",
                "period_end": "2025-12-31",
                "period_basis": "annual",
                "announcement_at": "2026-04-20T07:00:00+00:00",
                "source_asof": "2026-04-20T08:00:00+00:00",
                "currency": "CNY",
                "metrics_json": '{"revenue":"1000","parent_net_profit":"100"}',
            },
            {
                "instrument_id": "600000.SH",
                "statement_type": "balance",
                "period_end": "2025-12-31",
                "period_basis": "annual",
                "announcement_at": "2026-04-20T07:00:00+00:00",
                "source_asof": "2026-04-20T08:00:00+00:00",
                "currency": "CNY",
                "metrics_json": (
                    '{"total_assets":"500","total_liabilities":"300","parent_equity":"200"}'
                ),
            },
        ],
    )
    try:
        result = ingest_financial_reports_file(
            connection,
            file_path,
            source="fundamental-provider",
            batch_id="financial-csv-1",
            batch_size=1,
            temp_directory=tmp_path / "financial-reader-temp",
        )
        connection.execute(
            "UPDATE financial_report_versions SET ingested_at = source_asof"
        )
        history = query_financial_reports_asof(
            connection,
            source="fundamental-provider",
            asof=datetime(2026, 4, 21, tzinfo=UTC),
            instrument_id="600000.SH",
        )

        assert result.rows_processed == 2
        assert result.batch_size == 1
        assert len(history.items) == 2
        income = next(item for item in history.items if item.statement_type == "income")
        assert income.metrics["revenue"] == Decimal("1000")
        assert income.announcement_at == datetime(2026, 4, 20, 7, tzinfo=UTC)
    finally:
        connection.close()


def test_parquet_financial_report_import_defaults_currency_to_cny(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "reports.parquet"
    writer = duckdb.connect()
    path_literal = str(file_path).replace("'", "''")
    try:
        writer.execute(
            f"""
            COPY (
                SELECT
                    '600000.SH' AS instrument_id,
                    'income' AS statement_type,
                    DATE '2025-12-31' AS period_end,
                    'annual' AS period_basis,
                    TIMESTAMPTZ '2026-04-20 07:00:00+00:00' AS announcement_at,
                    TIMESTAMPTZ '2026-04-20 08:00:00+00:00' AS source_asof,
                    '{{"revenue":"1000","parent_net_profit":"100"}}' AS metrics_json
            ) TO '{path_literal}' (FORMAT PARQUET)
            """
        )
        result = ingest_financial_reports_file(
            connection,
            file_path,
            source="fundamental-provider",
            batch_id="financial-parquet-1",
        )
        row = connection.execute(
            "SELECT currency FROM financial_report_versions"
        ).fetchone()

        assert result.rows_processed == 1
        assert row == ("CNY",)
    finally:
        writer.close()
        connection.close()


def test_financial_report_import_rejects_naive_source_timestamp(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "reports-naive.csv"
    _write_csv(
        file_path,
        [
            {
                "instrument_id": "600000.SH",
                "statement_type": "income",
                "period_end": "2025-12-31",
                "period_basis": "annual",
                "announcement_at": "2026-04-20T07:00:00+00:00",
                "source_asof": "2026-04-20T08:00:00+00:00",
                "currency": "CNY",
                "metrics_json": '{"revenue":"1000"}',
            },
            {
                "instrument_id": "600000.SH",
                "statement_type": "income",
                "period_end": "2026-03-31",
                "period_basis": "quarter",
                "announcement_at": "2026-04-20T07:00:00+00:00",
                "source_asof": "2026-04-20T08:00:00",
                "currency": "CNY",
                "metrics_json": '{"revenue":"200"}',
            },
        ],
    )
    try:
        with pytest.raises(ValueError, match="timezone offset"):
            ingest_financial_reports_file(
                connection,
                file_path,
                source="fundamental-provider",
                batch_id="financial-naive",
            )
        assert connection.execute(
            "SELECT count(*) FROM financial_report_versions"
        ).fetchone()[0] == 0
        status = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='financial-naive'"
        ).fetchone()[0]
        assert status == "failed"
    finally:
        connection.close()


def test_financial_report_file_import_rolls_back_all_rows_on_invalid_metric(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "reports-invalid.csv"
    _write_csv(
        file_path,
        [
            {
                "instrument_id": "600000.SH",
                "statement_type": "income",
                "period_end": "2025-12-31",
                "period_basis": "annual",
                "announcement_at": "2026-04-20T07:00:00+00:00",
                "source_asof": "2026-04-20T08:00:00+00:00",
                "currency": "CNY",
                "metrics_json": '{"revenue":"1000"}',
            },
            {
                "instrument_id": "600000.SH",
                "statement_type": "income",
                "period_end": "2026-03-31",
                "period_basis": "quarter",
                "announcement_at": "2026-04-20T07:00:00+00:00",
                "source_asof": "2026-04-20T08:00:00+00:00",
                "currency": "CNY",
                "metrics_json": '{"unknown_metric":"1"}',
            },
        ],
    )
    try:
        with pytest.raises(ValueError, match="unsupported financial metric"):
            ingest_financial_reports_file(
                connection,
                file_path,
                source="fundamental-provider",
                batch_id="financial-invalid",
                batch_size=1,
            )
        assert connection.execute(
            "SELECT count(*) FROM financial_report_versions"
        ).fetchone()[0] == 0
        status = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='financial-invalid'"
        ).fetchone()[0]
        assert status == "failed"
    finally:
        connection.close()
