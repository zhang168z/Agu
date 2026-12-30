from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.storage import (
    InsufficientDiskSpaceError,
    initialize_database,
    initialize_schema,
    open_database,
)


def make_settings(data_dir: Path, *, min_free_disk_gb: int = 1) -> Settings:
    return Settings(
        data_dir=data_dir,
        log_level="INFO",
        max_workers=1,
        duckdb_memory_limit="512MB",
        duckdb_threads=1,
        min_free_disk_gb=min_free_disk_gb,
    )


def test_database_initializes_core_contracts_and_is_idempotent(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    try:
        expected = {
            "instrument_master",
            "trade_calendar",
            "daily_bars",
            "adjustment_factors",
            "data_batches",
            "provider_checkpoints",
            "index_daily_bars",
            "index_daily_bar_versions",
            "sector_master",
            "sector_membership",
            "sector_daily_bars",
            "price_limit_rules",
            "chart_samples",
            "daily_bar_versions",
            "instrument_master_versions",
            "trade_calendar_versions",
            "financial_report_versions",
            "market_review_versions",
            "strategy_versions",
            "strategy_version_events",
            "adjustment_factor_versions",
            "sector_master_versions",
            "sector_membership_versions",
            "sector_daily_bar_versions",
            "adjustment_convention_versions",
            "review_stock_snapshots",
            "review_limit_pool",
            "agu_schema_migrations",
        }
        actual = {
            row[0]
            for row in connection.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
            ).fetchall()
        }
        assert expected.issubset(actual)
        assert connection.execute(
            "SELECT MAX(version) FROM agu_schema_migrations"
        ).fetchone()[0] == 18
        initialize_schema(connection)
        assert connection.execute(
            "SELECT COUNT(*) FROM agu_schema_migrations"
        ).fetchone()[0] == 18
    finally:
        connection.close()


def test_default_database_path_uses_configured_data_directory(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "configured-data")
    connection = initialize_database(settings)
    try:
        assert (settings.data_dir / "agu.duckdb").is_file()
    finally:
        connection.close()


def test_read_only_connection_does_not_create_temp_directories(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    connection.close()
    temp_dir = settings.data_dir / "tmp"
    if temp_dir.exists():
        import shutil

        shutil.rmtree(temp_dir)

    connection = open_database(settings, read_only=True)
    try:
        assert connection.execute("SELECT COUNT(*) FROM agu_schema_migrations").fetchone()[0] == 18
        assert not temp_dir.exists()
    finally:
        connection.close()


def test_database_rejects_duplicate_daily_bar_key(tmp_path: Path) -> None:
    connection = initialize_database(make_settings(tmp_path / "data"))
    try:
        row = ("600000.SH", "2026-12-16", 10, 11, 9, 10.5, 1000, 10000, "fixture")
        connection.execute(
            """
            INSERT INTO daily_bars
            (instrument_id, trade_date, open, high, low, close, volume, turnover, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            row,
        )
        with pytest.raises(duckdb.ConstraintException):
            connection.execute(
                """
                INSERT INTO daily_bars
                (instrument_id, trade_date, open, high, low, close, volume, turnover, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
    finally:
        connection.close()


def test_disk_reserve_is_checked_before_any_storage_path_is_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "not-created"
    settings = make_settings(data_dir, min_free_disk_gb=10)
    monkeypatch.setattr(
        "agu.storage.shutil.disk_usage",
        lambda _path: type("Usage", (), {"free": 1024**3})(),
    )
    with pytest.raises(InsufficientDiskSpaceError):
        open_database(settings)
    assert not data_dir.exists()
    assert not (data_dir / "agu.duckdb").exists()



def test_schema_v2_database_migrates_to_v16(tmp_path: Path) -> None:
    database_path = tmp_path / "legacy-v2.duckdb"
    connection = duckdb.connect(str(database_path))
    try:
        connection.execute(
            """CREATE TABLE agu_schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        connection.execute("INSERT INTO agu_schema_migrations(version) VALUES (1), (2)")
        connection.execute(
            """CREATE TABLE provider_checkpoints (
                provider_id VARCHAR NOT NULL,
                dataset VARCHAR NOT NULL,
                scope_key VARCHAR NOT NULL DEFAULT '*',
                cursor_value VARCHAR,
                last_success_at TIMESTAMP,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (provider_id, dataset, scope_key)
            )"""
        )
        connection.execute(
            """CREATE TABLE adjustment_factors (
                instrument_id VARCHAR NOT NULL,
                trade_date DATE NOT NULL,
                adj_factor DECIMAL(24, 12) NOT NULL,
                source VARCHAR NOT NULL,
                source_asof TIMESTAMP,
                ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (instrument_id, trade_date)
            )"""
        )
        connection.execute(
            """CREATE TABLE trade_calendar (
                exchange VARCHAR NOT NULL,
                trade_date DATE NOT NULL,
                is_open BOOLEAN NOT NULL,
                previous_trade_date DATE,
                source VARCHAR NOT NULL,
                ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (exchange, trade_date)
            )"""
        )
        initialize_schema(connection)
        assert connection.execute(
            "SELECT MAX(version) FROM agu_schema_migrations"
        ).fetchone()[0] == 18
        assert connection.execute(
            """SELECT COUNT(*) FROM information_schema.tables
               WHERE table_name IN (
                   'index_daily_bars', 'sector_master', 'sector_membership',
                   'sector_daily_bars', 'price_limit_rules', 'instrument_classifications',
                   'chart_samples', 'daily_bar_versions',
                   'financial_report_versions', 'market_review_versions',
                   'strategy_versions', 'strategy_version_events', 'instrument_master_versions',
                   'trade_calendar_versions', 'index_daily_bar_versions',
                   'adjustment_factor_versions', 'sector_master_versions',
                   'sector_membership_versions', 'sector_daily_bar_versions',
                   'adjustment_convention_versions'
               )"""
        ).fetchone()[0] == 20
    finally:
        connection.close()


def test_schema_v13_migration_backfills_timestamped_index_bars(tmp_path: Path) -> None:
    connection = initialize_database(make_settings(tmp_path / "data"))
    source_asof = "2026-12-18 08:00:00"
    try:
        connection.execute("DELETE FROM agu_schema_migrations WHERE version >= 14")
        connection.execute("DROP TABLE index_daily_bar_versions")
        connection.execute(
            """
            INSERT INTO index_daily_bars (
                index_id, trade_date, open, high, low, close, volume,
                turnover, source, source_asof, ingested_at
            ) VALUES (
                '000300.SH', DATE '2026-12-18', 100, 101, 99, 100.5, 1000,
                500000, 'legacy-provider', ?, ?
            )
            """,
            [source_asof, source_asof],
        )

        initialize_schema(connection)

        version = connection.execute(
            """
            SELECT index_id, trade_date, close, source_asof, payload_hash,
                   ingest_batch_id
            FROM index_daily_bar_versions
            """
        ).fetchone()
        assert version[:4] == (
            "000300.SH",
            date(2026, 12, 18),
            Decimal("100.500000"),
            datetime(2026, 12, 18, 8),
        )
        assert len(version[4]) == 64
        assert version[5] == "legacy-backfill-v14"
        import_index_bars(
            connection,
            [
                IndexBar(
                    "000300.SH",
                    date(2026, 12, 18),
                    "100",
                    "101",
                    "99",
                    "100.5",
                    1000,
                    500000,
                    datetime(2026, 12, 18, 8, tzinfo=UTC),
                )
            ],
            source="legacy-provider",
            batch_id="post-migration-same-version",
        )
        assert connection.execute(
            "SELECT count(*) FROM index_daily_bar_versions"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT MAX(version) FROM agu_schema_migrations"
        ).fetchone()[0] == 18
    finally:
        connection.close()
