import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from agu.config import Settings
from agu.reference_data import import_reference_data_file
from agu.storage import initialize_database


def _connection(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    return initialize_database(settings)


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_csv_instrument_master_import_preserves_source_versions(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "instruments.csv"
    fields = [
        "instrument_id",
        "symbol",
        "exchange",
        "name",
        "instrument_type",
        "status",
        "list_date",
        "delist_date",
        "source_asof",
    ]
    _write_csv(
        path,
        fields,
        [
            {
                "instrument_id": "600000.SH",
                "symbol": "600000",
                "exchange": "SH",
                "name": "浦发银行",
                "instrument_type": "stock",
                "status": "active",
                "list_date": "1999-11-10",
                "delist_date": "",
                "source_asof": "2026-12-18T08:00:00+08:00",
            }
        ],
    )
    try:
        result = import_reference_data_file(
            connection,
            path,
            dataset="instrument_master",
            source="reference-provider",
            batch_id="instrument-file-1",
            batch_size=1,
            temp_directory=tmp_path / "instrument-reader-temp",
        )
        row = connection.execute(
            "SELECT name, list_date, status FROM instrument_master"
        ).fetchone()
        version_count = connection.execute(
            "SELECT count(*) FROM instrument_master_versions"
        ).fetchone()[0]

        assert result.rows_processed == 1
        assert row == ("浦发银行", date(1999, 11, 10), "active")
        assert version_count == 1
    finally:
        connection.close()


def test_csv_calendar_import_parses_boolean_and_previous_session(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "calendar.csv"
    _write_csv(
        path,
        ["exchange", "trade_date", "is_open", "previous_trade_date", "source_asof"],
        [
            {
                "exchange": "SH",
                "trade_date": "2026-12-18",
                "is_open": "true",
                "previous_trade_date": "2026-12-17",
                "source_asof": "2026-12-18T08:00:00+08:00",
            }
        ],
    )
    try:
        result = import_reference_data_file(
            connection,
            path,
            dataset="trade_calendar",
            source="calendar-provider",
            batch_id="calendar-file-1",
        )
        row = connection.execute(
            "SELECT is_open, previous_trade_date FROM trade_calendar"
        ).fetchone()

        assert result.rows_processed == 1
        assert row == (True, date(2026, 12, 17))
        assert connection.execute(
            "SELECT count(*) FROM trade_calendar_versions"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_parquet_adjustment_factor_import(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "adjustments.parquet"
    writer = duckdb.connect()
    literal = str(path).replace("'", "''")
    try:
        writer.execute(
            f"""
            COPY (
                SELECT
                    '600000.SH' AS instrument_id,
                    DATE '2026-12-18' AS trade_date,
                    1.25::DECIMAL(20, 8) AS adj_factor,
                    TIMESTAMPTZ '2026-12-18 08:00:00+08:00' AS source_asof
            ) TO '{literal}' (FORMAT PARQUET)
            """
        )
        result = import_reference_data_file(
            connection,
            path,
            dataset="adjustment_factors",
            source="adjustment-provider",
            batch_id="adjustment-file-1",
        )
        row = connection.execute(
            "SELECT adj_factor FROM adjustment_factors"
        ).fetchone()

        assert result.rows_processed == 1
        assert Decimal(str(row[0])) == Decimal("1.25")
    finally:
        writer.close()
        connection.close()


def test_classification_file_requires_timezone_aware_source_snapshot(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "classifications.csv"
    _write_csv(
        path,
        [
            "instrument_id",
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "source_asof",
        ],
        [
            {
                "instrument_id": "600000.SH",
                "exchange": "SH",
                "board": "main",
                "security_status": "active",
                "effective_from": "2026-01-01",
                "source_asof": "2026-01-02T08:00:00",
            }
        ],
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_reference_data_file(
                connection,
                path,
                dataset="instrument_classifications",
                source="classification-provider",
                batch_id="classification-naive",
            )
        assert connection.execute(
            "SELECT count(*) FROM instrument_classifications"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='classification-naive'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()


def test_instrument_file_import_rejects_naive_timestamp_after_aware_row(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "instruments-mixed.csv"
    fields = [
        "instrument_id",
        "symbol",
        "exchange",
        "name",
        "instrument_type",
        "status",
        "source_asof",
    ]
    rows = []
    for instrument_id, source_asof in [
        ("600000.SH", "2026-12-18T08:00:00+08:00"),
        ("600001.SH", "2026-12-18T08:00:00"),
    ]:
        rows.append(
            {
                "instrument_id": instrument_id,
                "symbol": instrument_id[:6],
                "exchange": "SH",
                "name": "测试证券",
                "instrument_type": "stock",
                "status": "active",
                "source_asof": source_asof,
            }
        )
    _write_csv(path, fields, rows)
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_reference_data_file(
                connection,
                path,
                dataset="instrument_master",
                source="reference-provider",
                batch_id="instrument-mixed",
                batch_size=1,
            )
        assert connection.execute(
            "SELECT count(*) FROM instrument_master"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='instrument-mixed'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()


def test_adjustment_factor_import_rejects_naive_source_timestamp(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "adjustments-naive.csv"
    _write_csv(
        path,
        ["instrument_id", "trade_date", "adj_factor", "source_asof"],
        [
            {
                "instrument_id": "600000.SH",
                "trade_date": "2026-12-18",
                "adj_factor": "1.25",
                "source_asof": "2026-12-18T08:00:00",
            }
        ],
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_reference_data_file(
                connection,
                path,
                dataset="adjustment_factors",
                source="adjustment-provider",
                batch_id="adjustment-naive",
            )
        assert connection.execute(
            "SELECT count(*) FROM adjustment_factors"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='adjustment-naive'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()
