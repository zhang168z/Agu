from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from agu.config import Settings
from agu.import_files import (
    ingest_daily_bars_file,
    iter_daily_bars_csv,
    iter_daily_bars_parquet,
)
from agu.storage import initialize_database


def test_csv_reader_streams_rows_and_uses_explicit_default_source_asof(tmp_path: Path):
    path = tmp_path / "bars.csv"
    path.write_text(
        "\ufeffInstrument_ID,Trade_Date,Open,High,Low,Close,Volume,Turnover\n"
        "600000.SH,2026-12-17,10,10.5,9.8,10.2,1000,10200\n"
        "600000.SH,2026-12-18,10.2,10.8,10.1,10.6,1200,12720\n",
        encoding="utf-8",
    )
    default_asof = datetime(2026, 12, 18, 8, tzinfo=UTC)

    rows = iter_daily_bars_csv(path, default_source_asof=default_asof)

    first = next(rows)
    assert first.instrument_id == "600000.SH"
    assert first.trade_date == "2026-12-17"
    assert first.close == "10.2"
    assert first.source_asof == default_asof
    assert next(rows).trade_date == "2026-12-18"
    with pytest.raises(StopIteration):
        next(rows)


def test_csv_reader_rejects_duplicate_normalized_headers_and_missing_asof(tmp_path: Path):
    duplicate = tmp_path / "duplicate.csv"
    duplicate.write_text(
        "instrument_id, Instrument_ID,trade_date,open,high,low,close,volume,source_asof\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="column names must be unique"):
        list(iter_daily_bars_csv(duplicate))

    missing_asof = tmp_path / "missing-asof.csv"
    missing_asof.write_text(
        "instrument_id,trade_date,open,high,low,close,volume\n"
        "600000.SH,2026-12-18,10,11,9,10,1000\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="source_asof"):
        list(iter_daily_bars_csv(missing_asof))


def test_parquet_reader_fetches_bounded_batches_and_normalizes_types(tmp_path: Path):
    path = tmp_path / "bars.parquet"
    writer = duckdb.connect(":memory:")
    try:
        writer.execute(
            """
            CREATE TABLE source_bars (
                instrument_id VARCHAR,
                trade_date DATE,
                open DECIMAL(10, 2),
                high DECIMAL(10, 2),
                low DECIMAL(10, 2),
                close DECIMAL(10, 2),
                volume BIGINT,
                turnover DECIMAL(18, 2),
                source_asof TIMESTAMPTZ
            )
            """
        )
        writer.execute(
            """
            INSERT INTO source_bars VALUES
            ('600000.SH', DATE '2026-12-17', 10, 10.5, 9.8, 10.2, 1000, 10200,
             TIMESTAMPTZ '2026-12-17 08:00:00+00'),
            ('600000.SH', DATE '2026-12-18', 10.2, 10.8, 10.1, 10.6, 1200, 12720,
             TIMESTAMPTZ '2026-12-18 08:00:00+00')
            """
        )
        writer.execute("COPY source_bars TO ? (FORMAT PARQUET)", [str(path)])
    finally:
        writer.close()

    rows = list(iter_daily_bars_parquet(path, batch_size=1))

    assert len(rows) == 2
    assert rows[0].trade_date == date(2026, 12, 17)
    assert rows[0].volume == 1000
    assert rows[0].source_asof == datetime(2026, 12, 17, 8, tzinfo=UTC)
    assert rows[1].close == Decimal("10.60")


def test_file_import_ingests_csv_atomically_in_configured_batches(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    path = tmp_path / "bars.csv"
    path.write_text(
        "instrument_id,trade_date,open,high,low,close,volume,source_asof\n"
        "600000.SH,2026-12-17,10,10.5,9.8,10.2,1000,2026-12-17T08:00:00+00:00\n"
        "600000.SH,2026-12-18,10.2,10.8,10.1,10.6,1200,2026-12-18T08:00:00+00:00\n",
        encoding="utf-8",
    )
    try:
        result = ingest_daily_bars_file(
            connection,
            path,
            source="local-csv",
            batch_id="csv-import",
            batch_size=1,
        )
        assert result.rows_processed == 2
        assert result.batch_size == 1
        assert connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM daily_bar_versions"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT status, row_count FROM data_batches WHERE batch_id = 'csv-import'"
        ).fetchone() == ("succeeded", 2)
    finally:
        connection.close()


def test_file_import_rolls_back_all_chunks_when_a_later_row_is_invalid(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    path = tmp_path / "invalid-bars.csv"
    path.write_text(
        "instrument_id,trade_date,open,high,low,close,volume,source_asof\\n"
        "600000.SH,2026-12-17,10,10.5,9.8,10.2,1000,2026-12-17T08:00:00+00:00\\n"
        "600000.SH,2026-12-18,10.2,10.3,10.1,10.6,1200,2026-12-18T08:00:00+00:00\\n",
        encoding="utf-8",
    )
    try:
        with pytest.raises(ValueError, match="high must be"):
            ingest_daily_bars_file(
                connection,
                path,
                source="local-csv",
                batch_id="invalid-csv-import",
                batch_size=1,
            )
        assert connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM daily_bar_versions"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status, row_count FROM data_batches "
            "WHERE batch_id = 'invalid-csv-import'"
        ).fetchone() == ("failed", 0)
    finally:
        connection.close()
