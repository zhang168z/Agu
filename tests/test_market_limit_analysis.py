from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.market_limit_analysis import calculate_market_limit_report
from agu.price_limits import PriceLimitRule, persist_price_limit_rules
from agu.reference_data import (
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_trading_calendar,
)
from agu.storage import initialize_database


def test_market_limit_report_is_point_in_time_and_counts_missing_coverage(tmp_path: Path):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    try:
        import_trading_calendar(
            connection,
            [
                TradingSession("SZ", date(2026, 12, 16), True),
                TradingSession("SZ", date(2026, 12, 17), True, date(2026, 12, 16)),
            ],
            source="fixture",
            batch_id="calendar",
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    "000001.SZ",
                    "SZ",
                    "MAIN",
                    "NORMAL",
                    date(2020, 1, 1),
                    datetime(2026, 12, 16, 8, tzinfo=UTC),
                    listing_date=date(1991, 4, 3),
                )
            ],
            source="fixture",
            batch_id="classifications",
        )
        persist_price_limit_rules(
            connection,
            [
                PriceLimitRule(
                    "SZ",
                    "MAIN",
                    "NORMAL",
                    date(2020, 1, 1),
                    None,
                    Decimal("0.10"),
                    0,
                    Decimal("0.01"),
                    "fixture",
                    datetime(2026, 12, 16, 8, tzinfo=UTC),
                )
            ],
        )
        connection.execute("UPDATE price_limit_rules SET ingested_at = source_asof")
        connection.execute("UPDATE instrument_classifications SET ingested_at = source_asof")
        ingest_daily_bars(
            connection,
            [
                DailyBar(
                    "000001.SZ",
                    "2026-12-16",
                    "10",
                    "10.5",
                    "9.9",
                    "10",
                    1000,
                    "10000",
                    datetime(2026, 12, 16, 8, tzinfo=UTC),
                ),
                DailyBar(
                    "000001.SZ",
                    "2026-12-17",
                    "10.5",
                    "11",
                    "10.4",
                    "11",
                    1200,
                    "13200",
                    datetime(2026, 12, 17, 8, tzinfo=UTC),
                ),
                DailyBar(
                    "000002.SZ",
                    "2026-12-17",
                    "10",
                    "10.2",
                    "9.8",
                    "10",
                    800,
                    "8000",
                    datetime(2026, 12, 17, 8, tzinfo=UTC),
                ),
            ],
            source="fixture",
            batch_id="bars",
        )
        report = calculate_market_limit_report(
            connection,
            date(2026, 12, 17),
            asof=datetime(2026, 12, 17, 9, tzinfo=UTC),
        )
        assert report.observed_count == 2
        assert report.classified_count == 1
        assert report.unknown_count == 1
        assert report.summary.limit_up_count == 1
        assert report.summary.unknown_count == 1
        assert report.summary.coverage_pct == Decimal("50.0")
    finally:
        connection.close()


def test_market_limit_report_rejects_naive_asof(tmp_path: Path):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            calculate_market_limit_report(
                connection, date(2026, 12, 17), asof=datetime(2026, 12, 17)
            )
    finally:
        connection.close()
