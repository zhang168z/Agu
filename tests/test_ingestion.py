from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars, ingest_daily_bars_file
from agu.storage import initialize_database


def make_connection(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        log_level="INFO",
        max_workers=1,
        duckdb_memory_limit="512MB",
        duckdb_threads=1,
        min_free_disk_gb=1,
    )
    return initialize_database(settings)


def bar(*, close: str = "10.50", asof: str = "2026-12-17T08:00:00+00:00") -> DailyBar:
    return DailyBar(
        instrument_id="600000.SH",
        trade_date="2026-12-16",
        open="10.00",
        high="11.00",
        low="9.80",
        close=close,
        volume=1000,
        turnover="10500.00",
        source_asof=datetime.fromisoformat(asof),
    )


def test_daily_bar_ingestion_is_idempotent_and_records_batches(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    try:
        first = ingest_daily_bars(connection, [bar()], source="fixture", batch_id="batch-1")
        second = ingest_daily_bars(connection, [bar()], source="fixture", batch_id="batch-2")
        assert first.rows_processed == 1
        assert second.rows_processed == 1
        assert connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM daily_bar_versions").fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM data_batches WHERE status='succeeded'"
        ).fetchone()[0] == 2
    finally:
        connection.close()


def test_older_source_snapshot_cannot_overwrite_newer_bar(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    try:
        ingest_daily_bars(connection, [bar(close="10.50")], source="fixture", batch_id="new")
        old = DailyBar(
            instrument_id="600000.SH",
            trade_date="2026-12-16",
            open="10.00",
            high="11.00",
            low="7.80",
            close="8.00",
            volume=1000,
            turnover="8000.00",
            source_asof=datetime.fromisoformat("2026-12-16T08:00:00+00:00"),
        )
        ingest_daily_bars(connection, [old], source="fixture", batch_id="old")
        close = connection.execute("SELECT close FROM daily_bars").fetchone()[0]
        assert str(close) == "10.500000"
        assert connection.execute("SELECT COUNT(*) FROM daily_bar_versions").fetchone()[0] == 2
    finally:
        connection.close()


def test_invalid_batch_rolls_back_all_rows_and_records_failure(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    invalid = DailyBar(
        instrument_id="600000.SH",
        trade_date="2026-12-16",
        open="10",
        high="9",
        low="8",
        close="9",
        volume=100,
    )
    try:
        with pytest.raises(ValueError, match="high must be"):
            ingest_daily_bars(
                connection, [bar(), invalid], source="fixture", batch_id="bad-batch", batch_size=1
            )
        assert connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='bad-batch'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()


def test_repeated_batch_id_is_rejected(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    try:
        ingest_daily_bars(connection, [bar()], source="fixture", batch_id="same")
        with pytest.raises(ValueError, match="batch_id already exists"):
            ingest_daily_bars(connection, [bar()], source="fixture", batch_id="same")
    finally:
        connection.close()


def test_multiple_versions_in_one_batch_keep_newest_canonical_row(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    newest = bar(close="10.50", asof="2026-12-17T09:00:00+00:00")
    older = bar(close="10.00", asof="2026-12-16T08:00:00+00:00")
    try:
        ingest_daily_bars(
            connection,
            [newest, older],
            source="fixture",
            batch_id="mixed-order",
            batch_size=10,
        )
        close = connection.execute("SELECT close FROM daily_bars").fetchone()[0]
        assert str(close) == "10.500000"
        assert connection.execute(
            "SELECT COUNT(*) FROM daily_bar_versions"
        ).fetchone()[0] == 2
    finally:
        connection.close()


def test_rows_without_source_timestamp_are_not_marked_point_in_time(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    unversioned = DailyBar(
        instrument_id="600000.SH",
        trade_date="2026-12-16",
        open="10.00",
        high="11.00",
        low="9.80",
        close="10.50",
        volume=1000,
        turnover="10500.00",
        source_asof=None,
    )
    try:
        ingest_daily_bars(
            connection,
            [unversioned],
            source="fixture",
            batch_id="unknown-asof",
        )
        assert connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM daily_bar_versions"
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_naive_source_asof_is_rejected_for_point_in_time_versions(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    naive = DailyBar(
        instrument_id="600000.SH",
        trade_date="2026-12-16",
        open="10.00",
        high="11.00",
        low="9.80",
        close="10.50",
        volume=1000,
        source_asof=datetime(2026, 12, 17, 8),
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            ingest_daily_bars(
                connection,
                [naive],
                source="fixture",
                batch_id="naive-asof",
            )
        assert connection.execute(
            "SELECT COUNT(*) FROM daily_bar_versions"
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_csv_file_ingestion_streams_in_batches_and_preserves_source_time(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    csv_path = tmp_path / "daily_bars.csv"
    csv_path.write_text(
        "instrument_id,trade_date,open,high,low,close,volume,turnover,source_asof\n"
        "600000.SH,2026-12-16,10.00,11.00,9.80,10.50,1000,10500.00,2026-12-17T08:00:00+08:00\n"
        "600000.SH,2026-12-17,10.50,11.20,10.10,11.00,1200,13200.00,2026-12-18T08:00:00+08:00\n",
        encoding="utf-8",
    )
    try:
        result = ingest_daily_bars_file(
            connection,
            csv_path,
            source="provider-csv",
            batch_id="csv-batch-1",
            batch_size=1,
            temp_directory=tmp_path / "csv-reader-temp",
        )

        assert result.rows_processed == 2
        assert connection.execute("SELECT count(*) FROM daily_bars").fetchone()[0] == 2
        assert connection.execute(
            "SELECT count(*) FROM daily_bar_versions"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT count(*) FROM data_batches WHERE batch_id='csv-batch-1' AND status='succeeded'"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_parquet_file_ingestion_supports_optional_turnover(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    parquet_path = tmp_path / "daily_bars.parquet"
    writer = duckdb.connect()
    parquet_literal = str(parquet_path).replace("'", "''")
    try:
        writer.execute(
            f"""
            COPY (
                SELECT
                    '600000.SH' AS instrument_id,
                    DATE '2026-12-16' AS trade_date,
                    10.00::DECIMAL(20, 6) AS open,
                    11.00::DECIMAL(20, 6) AS high,
                    9.80::DECIMAL(20, 6) AS low,
                    10.50::DECIMAL(20, 6) AS close,
                    1000::BIGINT AS volume,
                    TIMESTAMPTZ '2026-12-17 08:00:00+08:00' AS source_asof
            ) TO '{parquet_literal}' (FORMAT PARQUET)
            """,
        )
        result = ingest_daily_bars_file(
            connection,
            parquet_path,
            source="provider-parquet",
            batch_id="parquet-batch-1",
            batch_size=1,
            temp_directory=tmp_path / "parquet-reader-temp",
        )

        assert result.rows_processed == 1
        row = connection.execute(
            "SELECT turnover FROM daily_bars WHERE instrument_id='600000.SH'"
        ).fetchone()
        assert row == (None,)
        assert connection.execute(
            "SELECT count(*) FROM daily_bar_versions"
        ).fetchone()[0] == 1
    finally:
        writer.close()
        connection.close()


def test_file_ingestion_rejects_missing_source_timestamp_before_writing(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    csv_path = tmp_path / "missing_asof.csv"
    csv_path.write_text(
        "instrument_id,trade_date,open,high,low,close,volume\n"
        "600000.SH,2026-12-16,10.00,11.00,9.80,10.50,1000\n",
        encoding="utf-8",
    )
    try:
        with pytest.raises(ValueError, match="source_asof"):
            ingest_daily_bars_file(
                connection,
                csv_path,
                source="provider-csv",
                batch_id="missing-asof",
            )
        assert connection.execute("SELECT count(*) FROM daily_bars").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM data_batches").fetchone()[0] == 0
    finally:
        connection.close()


def test_file_ingestion_rolls_back_timezone_naive_source_timestamp(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    csv_path = tmp_path / "naive_asof.csv"
    csv_path.write_text(
        "instrument_id,trade_date,open,high,low,close,volume,source_asof\n"
        "600000.SH,2026-12-15,10.00,11.00,9.80,10.50,1000,2026-12-16T08:00:00+08:00\n"
        "600000.SH,2026-12-16,10.00,11.00,9.80,10.50,1000,2026-12-17T08:00:00\n",
        encoding="utf-8",
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            ingest_daily_bars_file(
                connection,
                csv_path,
                source="provider-csv",
                batch_id="naive-asof",
                temp_directory=tmp_path / "naive-reader-temp",
            )
        assert connection.execute("SELECT count(*) FROM daily_bars").fetchone()[0] == 0
        status = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='naive-asof'"
        ).fetchone()[0]
        assert status == "failed"
    finally:
        connection.close()


def test_file_ingestion_rejects_null_source_timestamp(tmp_path: Path) -> None:
    connection = make_connection(tmp_path)
    csv_path = tmp_path / "null_asof.csv"
    csv_path.write_text(
        "instrument_id,trade_date,open,high,low,close,volume,source_asof\n"
        "600000.SH,2026-12-16,10.00,11.00,9.80,10.50,1000,\n",
        encoding="utf-8",
    )
    try:
        with pytest.raises(ValueError, match="source_asof must be present"):
            ingest_daily_bars_file(
                connection,
                csv_path,
                source="provider-csv",
                batch_id="null-asof",
                temp_directory=tmp_path / "null-reader-temp",
            )
        assert connection.execute("SELECT count(*) FROM daily_bars").fetchone()[0] == 0
    finally:
        connection.close()
