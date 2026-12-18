from datetime import datetime
from pathlib import Path

import pytest

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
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
