from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.market_limit_analysis import calculate_market_limit_ladder
from agu.price_limits import PriceLimitRule, persist_price_limit_rules
from agu.reference_data import (
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_trading_calendar,
)
from agu.storage import initialize_database


def test_market_limit_ladder_counts_boards_and_first_to_second_promotion(
    tmp_path: Path,
):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    try:
        sessions = [
            TradingSession("SZ", date(2026, 12, 14), True),
            TradingSession("SZ", date(2026, 12, 15), True, date(2026, 12, 14)),
            TradingSession("SZ", date(2026, 12, 16), True, date(2026, 12, 15)),
            TradingSession("SZ", date(2026, 12, 17), True, date(2026, 12, 16)),
        ]
        import_trading_calendar(
            connection, sessions, source="fixture", batch_id="calendar"
        )
        classifications = [
            InstrumentClassification(
                instrument_id,
                "SZ",
                "MAIN",
                "NORMAL",
                date(2020, 1, 1),
                datetime(2026, 12, 14, 8, tzinfo=UTC),
                listing_date=date(1991, 4, 3),
            )
            for instrument_id in ("000001.SZ", "000002.SZ")
        ]
        import_instrument_classifications(
            connection,
            classifications,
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
                    datetime(2026, 12, 14, 8, tzinfo=UTC),
                )
            ],
        )
        connection.execute("UPDATE price_limit_rules SET ingested_at = source_asof")
        connection.execute("UPDATE instrument_classifications SET ingested_at = source_asof")
        bars = []
        fixtures = {
            "000001.SZ": [
                ("2026-12-14", "10", "10.2", "9.8", "10"),
                ("2026-12-15", "10", "10.2", "9.8", "10"),
                ("2026-12-16", "10.5", "11", "10.5", "11"),
                ("2026-12-17", "11.5", "12.1", "11.5", "12.1"),
            ],
            "000002.SZ": [
                ("2026-12-14", "10", "10.2", "9.8", "10"),
                ("2026-12-15", "10", "10.2", "9.8", "10"),
                ("2026-12-16", "10.5", "11", "10.5", "11"),
                ("2026-12-17", "11", "11.3", "10.9", "11.2"),
            ],
        }
        for instrument_id, daily in fixtures.items():
            for day, open_price, high, low, close in daily:
                bars.append(
                    DailyBar(
                        instrument_id,
                        day,
                        open_price,
                        high,
                        low,
                        close,
                        1000,
                        "10000",
                        datetime.fromisoformat(f"{day}T08:00:00+00:00"),
                    )
                )
        ingest_daily_bars(
            connection, bars, source="fixture", batch_id="bars", batch_size=3
        )
        result = calculate_market_limit_ladder(
            connection,
            date(2026, 12, 17),
            asof=datetime(2026, 12, 17, 9, tzinfo=UTC),
            lookback_sessions=3,
        )
        assert result.classified_instruments == 2
        assert result.streak_known_count == 2
        assert result.streak_unknown_count == 0
        assert result.first_board_count == 0
        assert result.second_board_count == 1
        assert result.max_known_board_height == 2
        assert result.promotion_sample_count == 2
        assert result.promoted_count == 1
        assert result.promotion_rate_pct == Decimal("50.0")
    finally:
        connection.close()
