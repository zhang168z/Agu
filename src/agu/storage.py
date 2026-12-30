"""Resource-bounded DuckDB storage and versioned core data contracts."""

from __future__ import annotations

import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb

from agu.config import Settings

SCHEMA_VERSION = 18
API_WRITE_LOCK = threading.RLock()


class InsufficientDiskSpaceError(RuntimeError):
    """Raised before database creation when the configured free-space reserve is unmet."""


class DatabaseBusyError(RuntimeError):
    """Raised when DuckDB file lock is held by another process."""


def _is_lock_conflict(exc: BaseException) -> bool:
    message = str(exc).lower()
    return (
        "could not set lock" in message
        or "being used by another process" in message
        or "conflicting lock" in message
        or "file is already open in" in message
        or "正在使用此文件" in message
    )


def _connection_config(settings: Settings, temp_dir: Path) -> dict[str, str]:
    return {
        "memory_limit": settings.duckdb_memory_limit,
        "threads": str(settings.duckdb_threads),
        "temp_directory": str(temp_dir),
    }


def _existing_parent(path: Path) -> Path:
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate


def _check_disk_reserve(path: Path, minimum_free_bytes: int) -> int:
    probe = _existing_parent(path)
    free_bytes = shutil.disk_usage(probe).free
    if free_bytes < minimum_free_bytes:
        required_gb = minimum_free_bytes / 1024**3
        free_gb = free_bytes / 1024**3
        raise InsufficientDiskSpaceError(
            f"Refusing database creation: {free_gb:.2f}GB free; "
            f"configured reserve is {required_gb:.2f}GB."
        )
    return free_bytes


def open_database(
    settings: Settings,
    database_path: Path | None = None,
    *,
    read_only: bool = False,
) -> duckdb.DuckDBPyConnection:
    """Open DuckDB with bounded resources and no filesystem writes in read-only mode."""
    target = (database_path or settings.data_dir / "agu.duckdb").expanduser().resolve()

    if read_only:
        if not target.is_file():
            raise FileNotFoundError(f"Database does not exist: {target}")
        connection = duckdb.connect(
            str(target),
            read_only=True,
            config={
                "memory_limit": settings.duckdb_memory_limit,
                "threads": str(settings.duckdb_threads),
            },
        )
        connection.execute("SET TimeZone = 'UTC'")
        return connection

    minimum_free = settings.min_free_disk_gb * 1024**3
    free_bytes = _check_disk_reserve(target.parent, minimum_free)
    temp_budget_mb = (free_bytes - minimum_free) // 1024**2
    if temp_budget_mb < 1:
        raise InsufficientDiskSpaceError(
            "At least 1MB must remain available above the configured disk reserve."
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = target.parent / "tmp" / "duckdb"
    temp_dir.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(
        str(target),
        config=_connection_config(settings, temp_dir),
    )
    connection.execute("SET TimeZone = 'UTC'")
    connection.execute(f"SET max_temp_directory_size = '{temp_budget_mb}MB'")
    return connection


def open_api_database(
    settings: Settings,
    database_path: Path | None = None,
) -> duckdb.DuckDBPyConnection:
    """Open an existing DuckDB file with a single consistent RW config for API threads.

    DuckDB refuses mixed read_only=True and read_only=False connections in the same
    process. Using one identical config lets concurrent API requests share the instance.
    """
    target = (database_path or settings.data_dir / "agu.duckdb").expanduser().resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Database does not exist: {target}")

    minimum_free = settings.min_free_disk_gb * 1024**3
    free_bytes = _check_disk_reserve(target.parent, minimum_free)
    temp_budget_mb = (free_bytes - minimum_free) // 1024**2
    if temp_budget_mb < 1:
        raise InsufficientDiskSpaceError(
            "At least 1MB must remain available above the configured disk reserve."
        )

    temp_dir = target.parent / "tmp" / "duckdb"
    temp_dir.mkdir(parents=True, exist_ok=True)
    # Retry briefly to absorb Windows close/reopen races when concurrent threads cycle connections.
    connection = None
    for attempt in range(6):
        try:
            connection = duckdb.connect(
                str(target),
                config=_connection_config(settings, temp_dir),
            )
            break
        except duckdb.IOException as exc:
            if not _is_lock_conflict(exc):
                raise
            if attempt >= 5:
                raise DatabaseBusyError("数据同步进行中，请稍后重试") from exc
            time.sleep(0.05)
    assert connection is not None
    connection.execute("SET TimeZone = 'UTC'")
    connection.execute(f"SET max_temp_directory_size = '{temp_budget_mb}MB'")
    return connection


def open_database_with_retry(
    settings: Settings,
    database_path: Path | None = None,
    *,
    read_only: bool = False,
    retries: int = 10,
    delay_seconds: float = 3.0,
) -> duckdb.DuckDBPyConnection:
    """Open DuckDB from CLI scripts, retrying briefly on cross-process lock conflicts."""
    last_error: duckdb.IOException | None = None
    for attempt in range(retries + 1):
        try:
            return open_database(settings, database_path, read_only=read_only)
        except duckdb.IOException as exc:
            if not _is_lock_conflict(exc) or attempt >= retries:
                raise
            last_error = exc
            time.sleep(delay_seconds)
    assert last_error is not None
    raise last_error


_CORE_DDL = (
    """
    CREATE TABLE instrument_master (
        instrument_id VARCHAR PRIMARY KEY,
        symbol VARCHAR NOT NULL,
        exchange VARCHAR NOT NULL,
        name VARCHAR NOT NULL,
        instrument_type VARCHAR NOT NULL,
        list_date DATE,
        delist_date DATE,
        status VARCHAR NOT NULL,
        source VARCHAR NOT NULL,
        source_asof TIMESTAMP,
        ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE trade_calendar (
        exchange VARCHAR NOT NULL,
        trade_date DATE NOT NULL,
        is_open BOOLEAN NOT NULL,
        previous_trade_date DATE,
        source VARCHAR NOT NULL,
        ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (exchange, trade_date)
    )
    """,
    """
    CREATE TABLE daily_bars (
        instrument_id VARCHAR NOT NULL,
        trade_date DATE NOT NULL,
        open DECIMAL(20, 6) NOT NULL,
        high DECIMAL(20, 6) NOT NULL,
        low DECIMAL(20, 6) NOT NULL,
        close DECIMAL(20, 6) NOT NULL,
        volume BIGINT NOT NULL,
        turnover DECIMAL(24, 4),
        source VARCHAR NOT NULL,
        source_asof TIMESTAMP,
        ingest_batch_id VARCHAR,
        ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (instrument_id, trade_date)
    )
    """,
    """
    CREATE TABLE adjustment_factors (
        instrument_id VARCHAR NOT NULL,
        trade_date DATE NOT NULL,
        adj_factor DECIMAL(24, 12) NOT NULL,
        source VARCHAR NOT NULL,
        source_asof TIMESTAMP,
        ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (instrument_id, trade_date)
    )
    """,
    """
    CREATE TABLE data_batches (
        batch_id VARCHAR PRIMARY KEY,
        dataset VARCHAR NOT NULL,
        source VARCHAR NOT NULL,
        status VARCHAR NOT NULL,
        started_at TIMESTAMP NOT NULL,
        finished_at TIMESTAMP,
        row_count BIGINT,
        content_hash VARCHAR,
        details_json VARCHAR
    )
    """,
)


def initialize_schema(connection: duckdb.DuckDBPyConnection) -> None:
    """Apply schema migrations atomically and safely on repeated startup."""
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS agu_schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        row = connection.execute(
            "SELECT COALESCE(MAX(version), 0) FROM agu_schema_migrations"
        ).fetchone()
        current_version = int(row[0])
        if current_version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema version {current_version} is newer than supported "
                f"version {SCHEMA_VERSION}."
            )
        if current_version < 1:
            for statement in _CORE_DDL:
                connection.execute(statement)
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (1)")
        if current_version < 2:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS provider_checkpoints (
                    provider_id VARCHAR NOT NULL,
                    dataset VARCHAR NOT NULL,
                    scope_key VARCHAR NOT NULL DEFAULT '*',
                    cursor_value VARCHAR,
                    last_success_at TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (provider_id, dataset, scope_key)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (2)")
        if current_version < 3:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS index_daily_bars (
                    index_id VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    open DECIMAL(20, 6) NOT NULL,
                    high DECIMAL(20, 6) NOT NULL,
                    low DECIMAL(20, 6) NOT NULL,
                    close DECIMAL(20, 6) NOT NULL,
                    volume BIGINT NOT NULL,
                    turnover DECIMAL(24, 4),
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (index_id, trade_date)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (3)")
        if current_version < 4:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sector_master (
                    sector_id VARCHAR PRIMARY KEY,
                    sector_name VARCHAR NOT NULL,
                    sector_type VARCHAR NOT NULL,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sector_membership (
                    sector_id VARCHAR NOT NULL,
                    instrument_id VARCHAR NOT NULL,
                    effective_from DATE NOT NULL,
                    effective_to DATE,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (sector_id, instrument_id, effective_from)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sector_daily_bars (
                    sector_id VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    open DECIMAL(20, 6) NOT NULL,
                    high DECIMAL(20, 6) NOT NULL,
                    low DECIMAL(20, 6) NOT NULL,
                    close DECIMAL(20, 6) NOT NULL,
                    volume BIGINT NOT NULL,
                    turnover DECIMAL(24, 4),
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (sector_id, trade_date)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (4)")
        if current_version < 5:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS price_limit_rules (
                    exchange VARCHAR NOT NULL,
                    board VARCHAR NOT NULL,
                    security_status VARCHAR NOT NULL,
                    effective_from DATE NOT NULL,
                    effective_to DATE,
                    limit_pct DECIMAL(8, 6),
                    no_limit_first_sessions INTEGER NOT NULL,
                    tick_size DECIMAL(12, 6) NOT NULL,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        exchange, board, security_status, effective_from, source, source_asof
                    ),
                    CHECK (effective_to IS NULL OR effective_to >= effective_from),
                    CHECK (limit_pct IS NULL OR (limit_pct > 0 AND limit_pct < 1)),
                    CHECK (no_limit_first_sessions >= 0),
                    CHECK (tick_size > 0)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (5)")
        if current_version < 6:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS instrument_classifications (
                    instrument_id VARCHAR NOT NULL,
                    exchange VARCHAR NOT NULL,
                    board VARCHAR NOT NULL,
                    security_status VARCHAR NOT NULL,
                    listing_date DATE,
                    effective_from DATE NOT NULL,
                    effective_to DATE,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        instrument_id, effective_from, source, source_asof
                    ),
                    CHECK (effective_to IS NULL OR effective_to >= effective_from)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (6)")
        if current_version < 7:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS chart_samples (
                    sample_id VARCHAR PRIMARY KEY,
                    instrument_id VARCHAR,
                    trade_date DATE,
                    timeframe VARCHAR NOT NULL,
                    label VARCHAR NOT NULL,
                    image_relpath VARCHAR NOT NULL UNIQUE,
                    original_filename VARCHAR NOT NULL,
                    content_type VARCHAR NOT NULL,
                    image_sha256 VARCHAR NOT NULL,
                    file_size_bytes BIGINT NOT NULL,
                    notes VARCHAR,
                    tags_json VARCHAR NOT NULL DEFAULT '[]',
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK (timeframe IN ('daily', 'weekly', 'monthly', 'intraday')),
                    CHECK (label IN ('preferred', 'rejected', 'neutral')),
                    CHECK (file_size_bytes > 0)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (7)")

        if current_version < 8:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_bar_versions (
                    instrument_id VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    open DECIMAL(20, 6) NOT NULL,
                    high DECIMAL(20, 6) NOT NULL,
                    low DECIMAL(20, 6) NOT NULL,
                    close DECIMAL(20, 6) NOT NULL,
                    volume BIGINT NOT NULL,
                    turnover DECIMAL(24, 4),
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL,
                    ingest_batch_id VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        instrument_id, trade_date, source, source_asof, payload_hash
                    ),
                    CHECK (high >= open AND high >= close AND high >= low),
                    CHECK (low <= open AND low <= close AND low <= high),
                    CHECK (volume >= 0),
                    CHECK (turnover IS NULL OR turnover >= 0)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (8)")

        if current_version < 9:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS financial_report_versions (
                    instrument_id VARCHAR NOT NULL,
                    statement_type VARCHAR NOT NULL,
                    period_end DATE NOT NULL,
                    period_basis VARCHAR NOT NULL,
                    announcement_at TIMESTAMP NOT NULL,
                    currency VARCHAR NOT NULL,
                    metrics_json VARCHAR NOT NULL,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL,
                    ingest_batch_id VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        instrument_id, statement_type, period_end, source,
                        source_asof, payload_hash
                    ),
                    CHECK (statement_type IN ('income', 'balance', 'cashflow', 'indicator')),
                    CHECK (period_basis IN ('quarter', 'ytd', 'annual')),
                    CHECK (length(currency) = 3)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (9)")

        if current_version < 10:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS market_review_versions (
                    snapshot_id VARCHAR PRIMARY KEY,
                    trade_date DATE NOT NULL,
                    review_asof TIMESTAMP NOT NULL,
                    index_id VARCHAR NOT NULL,
                    report_json VARCHAR NOT NULL,
                    source_timestamps_json VARCHAR NOT NULL,
                    payload_hash VARCHAR NOT NULL,
                    schema_version INTEGER NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (trade_date, review_asof, index_id, payload_hash)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (10)")

        if current_version < 11:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS strategy_versions (
                    strategy_id VARCHAR NOT NULL,
                    version INTEGER NOT NULL,
                    strategy_name VARCHAR NOT NULL,
                    hypothesis VARCHAR NOT NULL,
                    config_json VARCHAR NOT NULL,
                    code_hash VARCHAR NOT NULL,
                    parent_version INTEGER,
                    created_by VARCHAR NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (strategy_id, version),
                    CHECK (version >= 1),
                    CHECK (length(code_hash) = 64)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS strategy_version_events (
                    event_id VARCHAR PRIMARY KEY,
                    strategy_id VARCHAR NOT NULL,
                    version INTEGER NOT NULL,
                    event_type VARCHAR NOT NULL,
                    from_status VARCHAR,
                    to_status VARCHAR NOT NULL,
                    actor VARCHAR NOT NULL,
                    event_at TIMESTAMP NOT NULL,
                    details_json VARCHAR NOT NULL,
                    FOREIGN KEY (strategy_id, version)
                        REFERENCES strategy_versions (strategy_id, version),
                    CHECK (event_type IN (
                        'created', 'validation_passed', 'validation_failed',
                        'approved', 'rejected', 'retired'
                    )),
                    CHECK (to_status IN (
                        'experimental', 'validated', 'formal', 'rejected', 'retired'
                    ))
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (11)")

        if current_version < 12:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS instrument_master_versions (
                    instrument_id VARCHAR NOT NULL,
                    symbol VARCHAR NOT NULL,
                    exchange VARCHAR NOT NULL,
                    name VARCHAR NOT NULL,
                    instrument_type VARCHAR NOT NULL,
                    list_date DATE,
                    delist_date DATE,
                    status VARCHAR NOT NULL,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        instrument_id, source, source_asof, payload_hash
                    ),
                    CHECK (length(payload_hash) = 64),
                    CHECK (delist_date IS NULL OR list_date IS NULL OR delist_date >= list_date)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (12)")

        if current_version < 13:
            connection.execute(
                "ALTER TABLE trade_calendar ADD COLUMN IF NOT EXISTS source_asof TIMESTAMP"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_calendar_versions (
                    exchange VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    is_open BOOLEAN NOT NULL,
                    previous_trade_date DATE,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        exchange, trade_date, source, source_asof, payload_hash
                    ),
                    CHECK (length(payload_hash) = 64)
                )
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (13)")
        if current_version < 14:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS index_daily_bar_versions (
                    index_id VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    open DECIMAL(20, 6) NOT NULL,
                    high DECIMAL(20, 6) NOT NULL,
                    low DECIMAL(20, 6) NOT NULL,
                    close DECIMAL(20, 6) NOT NULL,
                    volume BIGINT NOT NULL,
                    turnover DECIMAL(24, 4),
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL,
                    ingest_batch_id VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        index_id, trade_date, source, source_asof, payload_hash
                    ),
                    CHECK (length(payload_hash) = 64),
                    CHECK (high >= open AND high >= close AND high >= low),
                    CHECK (low <= open AND low <= close AND low <= high),
                    CHECK (volume >= 0),
                    CHECK (turnover IS NULL OR turnover >= 0)
                )
                """
            )
            connection.execute(
                """
                INSERT INTO index_daily_bar_versions (
                    index_id, trade_date, open, high, low, close, volume,
                    turnover, source, source_asof, payload_hash, ingest_batch_id,
                    ingested_at
                )
                SELECT
                    index_id, trade_date, open, high, low, close, volume,
                    turnover, source, source_asof,
                    sha256(concat_ws(
                        '|',
                        index_id,
                        strftime(trade_date, '%Y-%m-%d'),
                        printf('%.6f', open),
                        printf('%.6f', high),
                        printf('%.6f', low),
                        printf('%.6f', close),
                        CAST(volume AS VARCHAR),
                        COALESCE(printf('%.4f', turnover), ''),
                        source,
                        strftime(source_asof, '%Y-%m-%dT%H:%M:%S.%f')
                    )),
                    'legacy-backfill-v14',
                    ingested_at
                FROM index_daily_bars
                WHERE source_asof IS NOT NULL
                ON CONFLICT DO NOTHING
                """
            )
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (14)")

        if current_version < 15:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS adjustment_factor_versions (
                    instrument_id VARCHAR NOT NULL, trade_date DATE NOT NULL,
                    adj_factor DECIMAL(24, 12) NOT NULL, source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL, payload_hash VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (instrument_id, trade_date, source, source_asof, payload_hash),
                    CHECK (adj_factor > 0), CHECK (length(payload_hash) = 64)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS sector_master_versions (
                    sector_id VARCHAR NOT NULL, sector_name VARCHAR NOT NULL,
                    sector_type VARCHAR NOT NULL, source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL, payload_hash VARCHAR NOT NULL,
                    ingest_batch_id VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (sector_id, source, source_asof, payload_hash),
                    CHECK (length(payload_hash) = 64)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS sector_membership_versions (
                    sector_id VARCHAR NOT NULL, instrument_id VARCHAR NOT NULL,
                    effective_from DATE NOT NULL, effective_to DATE,
                    source VARCHAR NOT NULL, source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL, ingest_batch_id VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (
                        sector_id, instrument_id, effective_from,
                        source, source_asof, payload_hash
                    ),
                    CHECK (effective_to IS NULL OR effective_to >= effective_from),
                    CHECK (length(payload_hash) = 64)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS sector_daily_bar_versions (
                    sector_id VARCHAR NOT NULL, trade_date DATE NOT NULL,
                    open DECIMAL(20, 6) NOT NULL, high DECIMAL(20, 6) NOT NULL,
                    low DECIMAL(20, 6) NOT NULL, close DECIMAL(20, 6) NOT NULL,
                    volume BIGINT NOT NULL, turnover DECIMAL(24, 4),
                    source VARCHAR NOT NULL, source_asof TIMESTAMP NOT NULL,
                    payload_hash VARCHAR NOT NULL, ingest_batch_id VARCHAR NOT NULL,
                    ingested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (sector_id, trade_date, source, source_asof, payload_hash),
                    CHECK (high >= open AND high >= close AND high >= low),
                    CHECK (low <= open AND low <= close AND low <= high),
                    CHECK (volume >= 0), CHECK (turnover IS NULL OR turnover >= 0),
                    CHECK (length(payload_hash) = 64)
                )
            """)
            connection.execute("""
                INSERT INTO adjustment_factor_versions
                SELECT instrument_id, trade_date, adj_factor, source, source_asof,
                       sha256(concat_ws('|', instrument_id,
                           strftime(trade_date, '%Y-%m-%d'),
                           printf('%.12f', adj_factor))),
                       ingested_at
                FROM adjustment_factors WHERE source_asof IS NOT NULL
                ON CONFLICT DO NOTHING
            """)
            connection.execute("""
                INSERT INTO sector_master_versions
                SELECT sector_id, sector_name, sector_type, source, source_asof,
                       sha256(concat_ws('|', sector_id, sector_name, sector_type)),
                       'legacy-backfill-v15', ingested_at
                FROM sector_master WHERE source_asof IS NOT NULL
                ON CONFLICT DO NOTHING
            """)
            connection.execute("""
                INSERT INTO sector_membership_versions
                SELECT sector_id, instrument_id, effective_from, effective_to,
                       source, source_asof,
                       sha256(concat_ws('|', sector_id, instrument_id,
                           strftime(effective_from, '%Y-%m-%d'),
                           COALESCE(strftime(effective_to, '%Y-%m-%d'), ''))),
                       'legacy-backfill-v15', ingested_at
                FROM sector_membership WHERE source_asof IS NOT NULL
                ON CONFLICT DO NOTHING
            """)
            connection.execute("""
                INSERT INTO sector_daily_bar_versions
                SELECT sector_id, trade_date, open, high, low, close, volume,
                       turnover, source, source_asof,
                       sha256(concat_ws('|', sector_id,
                           strftime(trade_date, '%Y-%m-%d'),
                           printf('%.6f', open), printf('%.6f', high),
                           printf('%.6f', low), printf('%.6f', close),
                           CAST(volume AS VARCHAR),
                           COALESCE(printf('%.4f', turnover), ''))),
                       'legacy-backfill-v15', ingested_at
                FROM sector_daily_bars WHERE source_asof IS NOT NULL
                ON CONFLICT DO NOTHING
            """)
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (15)")

        if current_version < 16:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS adjustment_convention_versions (
                    provider_id VARCHAR NOT NULL,
                    convention_id VARCHAR NOT NULL,
                    version INTEGER NOT NULL,
                    factor_semantic_type VARCHAR NOT NULL,
                    direction VARCHAR NOT NULL,
                    normalization_method VARCHAR NOT NULL,
                    basis_date DATE NOT NULL,
                    effective_from DATE NOT NULL,
                    effective_to DATE,
                    evidence_url VARCHAR NOT NULL,
                    evidence_reference VARCHAR NOT NULL,
                    validation_fixture_set VARCHAR NOT NULL,
                    status VARCHAR NOT NULL,
                    reviewed_at TIMESTAMP,
                    reviewer VARCHAR,
                    payload_hash VARCHAR NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (provider_id, convention_id, version, payload_hash),
                    CHECK (version >= 1),
                    CHECK (status IN ('unverified', 'verified', 'rejected')),
                    CHECK (effective_to IS NULL OR effective_to >= effective_from),
                    CHECK (length(payload_hash) = 64),
                    CHECK (
                        status <> 'verified'
                        OR (reviewed_at IS NOT NULL AND reviewer IS NOT NULL)
                    )
                )
            """)
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (16)")

        if current_version < 17:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS paper_accounts (
                    account_id VARCHAR PRIMARY KEY,
                    name VARCHAR NOT NULL,
                    initial_cash DECIMAL(20, 4) NOT NULL,
                    cash DECIMAL(20, 4) NOT NULL,
                    realized_pnl_total DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    total_fees_paid DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    max_single_position_pct DECIMAL(6, 4) NOT NULL DEFAULT 0.25,
                    max_total_exposure_pct DECIMAL(6, 4) NOT NULL DEFAULT 0.90,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK (initial_cash > 0),
                    CHECK (cash >= 0),
                    CHECK (max_single_position_pct > 0 AND max_single_position_pct <= 1),
                    CHECK (max_total_exposure_pct > 0 AND max_total_exposure_pct <= 1)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS paper_positions (
                    account_id VARCHAR NOT NULL,
                    instrument_id VARCHAR NOT NULL,
                    quantity INTEGER NOT NULL,
                    avg_cost DECIMAL(20, 6) NOT NULL,
                    last_buy_date DATE,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (account_id, instrument_id),
                    CHECK (quantity >= 0),
                    CHECK (avg_cost >= 0)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS paper_orders (
                    order_id VARCHAR PRIMARY KEY,
                    account_id VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    instrument_id VARCHAR NOT NULL,
                    side VARCHAR NOT NULL,
                    quantity INTEGER NOT NULL,
                    price DECIMAL(20, 6) NOT NULL,
                    status VARCHAR NOT NULL,
                    reason VARCHAR,
                    gross_notional DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    commission DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    stamp_tax DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    transfer_fee DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    total_fees DECIMAL(20, 4) NOT NULL DEFAULT 0,
                    realized_pnl DECIMAL(20, 4),
                    strategy_ref VARCHAR,
                    notes VARCHAR,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK (side IN ('buy', 'sell')),
                    CHECK (status IN ('filled', 'rejected')),
                    CHECK (quantity > 0),
                    CHECK (price > 0)
                )
            """)
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (17)")

        if current_version < 18:
            # shortcut: non-versioned daily snapshots for beginner review UI;
            # move to versioned tables if strict PIT replay is needed.
            connection.execute("""
                CREATE TABLE IF NOT EXISTS review_stock_snapshots (
                    trade_date DATE NOT NULL,
                    instrument_id VARCHAR NOT NULL,
                    float_mv DECIMAL(24, 4),
                    total_mv DECIMAL(24, 4),
                    turnover_rate DECIMAL(12, 4),
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    PRIMARY KEY (trade_date, instrument_id)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS review_limit_pool (
                    trade_date DATE NOT NULL,
                    instrument_id VARCHAR NOT NULL,
                    pool VARCHAR NOT NULL,
                    first_seal_time VARCHAR,
                    last_seal_time VARCHAR,
                    open_count INTEGER,
                    seal_amount DECIMAL(24, 4),
                    board_count INTEGER,
                    industry VARCHAR,
                    source VARCHAR NOT NULL,
                    source_asof TIMESTAMP NOT NULL,
                    PRIMARY KEY (trade_date, instrument_id, pool),
                    CHECK (pool IN ('zt', 'zb', 'dt'))
                )
            """)
            connection.execute("INSERT INTO agu_schema_migrations (version) VALUES (18)")

        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise


def initialize_database(
    settings: Settings,
    database_path: Path | None = None,
) -> duckdb.DuckDBPyConnection:
    """Open the database and ensure the current schema is installed."""
    connection = open_database(settings, database_path)
    try:
        initialize_schema(connection)
    except Exception:
        connection.close()
        raise
    return connection


@dataclass(frozen=True, slots=True)
class StoragePlan:
    data_dir: Path
    database_path: Path
    data_dir_exists: bool
    database_exists: bool
    free_disk_bytes: int
    required_free_disk_bytes: int

    @property
    def can_initialize(self) -> bool:
        return self.free_disk_bytes >= self.required_free_disk_bytes


def inspect_storage(settings: Settings) -> StoragePlan:
    """Inspect the target volume without creating directories or files."""
    data_dir = settings.data_dir
    database_path = data_dir / "agu.duckdb"
    probe = _existing_parent(data_dir)
    free_bytes = shutil.disk_usage(probe).free
    return StoragePlan(
        data_dir=data_dir,
        database_path=database_path,
        data_dir_exists=data_dir.exists(),
        database_exists=database_path.is_file(),
        free_disk_bytes=free_bytes,
        required_free_disk_bytes=settings.min_free_disk_gb * 1024**3 + 1024**2,
    )
