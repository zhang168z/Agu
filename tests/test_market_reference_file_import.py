import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from agu.config import Settings
from agu.price_limits import (
    import_price_limit_rules_file,
    load_price_limit_rules,
)
from agu.sector_data import import_sector_data_file
from agu.storage import initialize_database


def _connection(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    return initialize_database(settings)


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_csv_sector_master_and_membership_imports(tmp_path: Path):
    connection = _connection(tmp_path)
    sector_path = tmp_path / "sectors.csv"
    _write_csv(
        sector_path,
        ["sector_id", "sector_name", "sector_type", "source_asof"],
        [
            {
                "sector_id": "SW1-801010",
                "sector_name": "银行",
                "sector_type": "industry",
                "source_asof": "2026-12-18T08:00:00+08:00",
            }
        ],
    )
    membership_path = tmp_path / "membership.csv"
    _write_csv(
        membership_path,
        [
            "sector_id",
            "instrument_id",
            "effective_from",
            "effective_to",
            "source_asof",
        ],
        [
            {
                "sector_id": "SW1-801010",
                "instrument_id": "600000.SH",
                "effective_from": "2026-01-01",
                "effective_to": "",
                "source_asof": "2026-12-18T08:00:00+08:00",
            }
        ],
    )
    try:
        sector_count = import_sector_data_file(
            connection,
            sector_path,
            dataset="sector_master",
            source="sector-provider",
            batch_id="sector-master-1",
            batch_size=1,
        )
        membership_count = import_sector_data_file(
            connection,
            membership_path,
            dataset="sector_membership",
            source="sector-provider",
            batch_id="sector-membership-1",
            batch_size=1,
        )
        assert sector_count == 1
        assert membership_count == 1
        assert connection.execute(
            "SELECT sector_name FROM sector_master WHERE sector_id='SW1-801010'"
        ).fetchone() == ("银行",)
        assert connection.execute(
            "SELECT instrument_id, effective_from FROM sector_membership"
        ).fetchone() == ("600000.SH", date(2026, 1, 1))
    finally:
        connection.close()


def test_parquet_sector_bar_import(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "sector-bars.parquet"
    writer = duckdb.connect()
    literal = str(path).replace("'", "''")
    try:
        writer.execute(
            f"""
            COPY (
                SELECT
                    'SW1-801010' AS sector_id,
                    DATE '2026-12-18' AS trade_date,
                    100::DECIMAL(20, 6) AS open,
                    102::DECIMAL(20, 6) AS high,
                    99::DECIMAL(20, 6) AS low,
                    101::DECIMAL(20, 6) AS close,
                    100000::BIGINT AS volume,
                    TIMESTAMPTZ '2026-12-18 08:00:00+08:00' AS source_asof
            ) TO '{literal}' (FORMAT PARQUET)
            """
        )
        count = import_sector_data_file(
            connection,
            path,
            dataset="sector_daily_bars",
            source="sector-provider",
            batch_id="sector-bars-1",
            temp_directory=tmp_path / "sector-reader-temp",
        )
        row = connection.execute(
            "SELECT close, turnover FROM sector_daily_bars"
        ).fetchone()
        assert count == 1
        assert row == (Decimal("101.000000"), None)
    finally:
        writer.close()
        connection.close()


def test_sector_import_rejects_naive_source_timestamp(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "sectors-naive.csv"
    _write_csv(
        path,
        ["sector_id", "sector_name", "sector_type", "source_asof"],
        [
            {
                "sector_id": "SW1-801010",
                "sector_name": "银行",
                "sector_type": "industry",
                "source_asof": "2026-12-18T08:00:00",
            }
        ],
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_sector_data_file(
                connection,
                path,
                dataset="sector_master",
                source="sector-provider",
                batch_id="sector-naive",
            )
        assert connection.execute(
            "SELECT count(*) FROM sector_master"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='sector-naive'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()


def test_price_limit_rule_csv_import_and_asof_read(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "price-limit-rules.csv"
    _write_csv(
        path,
        [
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "effective_to",
            "limit_pct",
            "no_limit_first_sessions",
            "tick_size",
            "source_asof",
        ],
        [
            {
                "exchange": "SZ",
                "board": "MAIN",
                "security_status": "ACTIVE",
                "effective_from": "2026-01-01",
                "effective_to": "",
                "limit_pct": "0.10",
                "no_limit_first_sessions": "5",
                "tick_size": "0.01",
                "source_asof": "2026-12-18T08:00:00+08:00",
            }
        ],
    )
    try:
        count = import_price_limit_rules_file(
            connection,
            path,
            source="rule-provider",
            batch_id="price-rules-1",
            batch_size=1,
            temp_directory=tmp_path / "price-rule-reader-temp",
        )
        rows = connection.execute(
            "SELECT limit_pct, source FROM price_limit_rules"
        ).fetchall()
        assert count == 1
        assert rows == [(Decimal("0.100000"), "rule-provider")]
        cutoff = datetime(2026, 12, 19, tzinfo=UTC)
        assert load_price_limit_rules(
            connection,
            exchange="SZ",
            board="MAIN",
            security_status="ACTIVE",
            trade_date=date(2026, 12, 18),
            asof=cutoff,
        ) == []
        connection.execute(
            "UPDATE price_limit_rules SET ingested_at = source_asof"
        )
        eligible = load_price_limit_rules(
            connection,
            exchange="SZ",
            board="MAIN",
            security_status="ACTIVE",
            trade_date=date(2026, 12, 18),
            asof=cutoff,
        )
        assert len(eligible) == 1
        assert eligible[0].limit_pct == Decimal("0.100000")
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='price-rules-1'"
        ).fetchone()[0] == "succeeded"
    finally:
        connection.close()


def test_price_limit_rule_import_rejects_naive_source_timestamp(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "price-limit-rules-naive.csv"
    _write_csv(
        path,
        [
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "no_limit_first_sessions",
            "tick_size",
            "source_asof",
        ],
        [
            {
                "exchange": "SZ",
                "board": "MAIN",
                "security_status": "ACTIVE",
                "effective_from": "2026-01-01",
                "no_limit_first_sessions": "5",
                "tick_size": "0.01",
                "source_asof": "2026-12-18T08:00:00",
            }
        ],
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_price_limit_rules_file(
                connection,
                path,
                source="rule-provider",
                batch_id="price-rules-naive",
            )
        assert connection.execute(
            "SELECT count(*) FROM price_limit_rules"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='price-rules-naive'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()


def test_price_limit_import_rolls_back_same_source_timestamp_conflict(tmp_path: Path):
    connection = _connection(tmp_path)
    path = tmp_path / "price-limit-rules-conflict.csv"
    fields = [
        "exchange",
        "board",
        "security_status",
        "effective_from",
        "limit_pct",
        "no_limit_first_sessions",
        "tick_size",
        "source_asof",
    ]
    rows = []
    for limit_pct in ("0.10", "0.20"):
        rows.append(
            {
                "exchange": "SZ",
                "board": "MAIN",
                "security_status": "ACTIVE",
                "effective_from": "2026-01-01",
                "limit_pct": limit_pct,
                "no_limit_first_sessions": "5",
                "tick_size": "0.01",
                "source_asof": "2026-12-18T08:00:00+08:00",
            }
        )
    _write_csv(path, fields, rows)
    try:
        with pytest.raises(ValueError, match="conflicting price-limit payload"):
            import_price_limit_rules_file(
                connection,
                path,
                source="rule-provider",
                batch_id="price-rules-conflict",
                batch_size=1,
            )
        assert connection.execute(
            "SELECT count(*) FROM price_limit_rules"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='price-rules-conflict'"
        ).fetchone()[0] == "failed"
    finally:
        connection.close()
