from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from agu.backtest_data import load_benchmark_closes
from agu.config import Settings
from agu.index_data import import_index_bars_file
from agu.storage import initialize_database


def _connection(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    return initialize_database(settings)


def test_csv_index_import_preserves_source_revisions_for_benchmark_asof(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "index.csv"
    trade_date = date(2026, 12, 18)
    file_path.write_text(
        "index_id,trade_date,open,high,low,close,volume,source_asof\n"
        "000300.SH,2026-12-18,100,101,99,100,1000,2026-12-18T08:00:00+08:00\n"
        "000300.SH,2026-12-18,100,102,99,101,1100,2026-12-21T08:00:00+08:00\n",
        encoding="utf-8",
    )
    try:
        processed = import_index_bars_file(
            connection,
            file_path,
            source="index-provider",
            batch_id="index-csv-1",
            batch_size=1,
            temp_directory=tmp_path / "index-reader-temp",
        )
        connection.execute(
            "UPDATE index_daily_bar_versions SET ingested_at = source_asof"
        )
        historical = load_benchmark_closes(
            connection,
            "000300.SH",
            start_date=trade_date,
            end_date=trade_date,
            asof=datetime(2026, 12, 19, 23, tzinfo=UTC),
        )
        revised = load_benchmark_closes(
            connection,
            "000300.SH",
            start_date=trade_date,
            end_date=trade_date,
            asof=datetime(2026, 12, 22, 23, tzinfo=UTC),
        )

        assert processed == 2
        assert historical == {trade_date: Decimal("100.000000")}
        assert revised == {trade_date: Decimal("101.000000")}
        assert connection.execute(
            "SELECT count(*) FROM index_daily_bar_versions"
        ).fetchone()[0] == 2
    finally:
        connection.close()


def test_parquet_index_import_allows_missing_turnover(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "index.parquet"
    writer = duckdb.connect()
    path_literal = str(file_path).replace("'", "''")
    try:
        writer.execute(
            f"""
            COPY (
                SELECT
                    '000300.SH' AS index_id,
                    DATE '2026-12-18' AS trade_date,
                    100::DECIMAL(20, 6) AS open,
                    101::DECIMAL(20, 6) AS high,
                    99::DECIMAL(20, 6) AS low,
                    100.5::DECIMAL(20, 6) AS close,
                    1000::BIGINT AS volume,
                    TIMESTAMPTZ '2026-12-18 08:00:00+08:00' AS source_asof
            ) TO '{path_literal}' (FORMAT PARQUET)
            """
        )
        processed = import_index_bars_file(
            connection,
            file_path,
            source="index-provider",
            batch_id="index-parquet-1",
            temp_directory=tmp_path / "index-parquet-reader-temp",
        )
        row = connection.execute(
            "SELECT turnover FROM index_daily_bars WHERE index_id='000300.SH'"
        ).fetchone()

        assert processed == 1
        assert row == (None,)
        assert connection.execute(
            "SELECT count(*) FROM index_daily_bar_versions"
        ).fetchone()[0] == 1
    finally:
        writer.close()
        connection.close()


def test_index_file_import_rejects_timezone_naive_source_asof(tmp_path: Path):
    connection = _connection(tmp_path)
    file_path = tmp_path / "index-naive.csv"
    file_path.write_text(
        "index_id,trade_date,open,high,low,close,volume,source_asof\n"
        "000300.SH,2026-12-17,100,101,99,100,1000,2026-12-17T08:00:00+08:00\n"
        "000300.SH,2026-12-18,100,101,99,100,1000,2026-12-18T08:00:00\n",
        encoding="utf-8",
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_index_bars_file(
                connection,
                file_path,
                source="index-provider",
                batch_id="index-naive",
                temp_directory=tmp_path / "index-naive-reader-temp",
            )
        assert connection.execute(
            "SELECT count(*) FROM index_daily_bars"
        ).fetchone()[0] == 0
        status = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='index-naive'"
        ).fetchone()[0]
        assert status == "failed"
    finally:
        connection.close()
