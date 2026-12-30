from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.price_limits import PriceLimitRule, persist_price_limit_rules
from agu.reference_data import (
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_trading_calendar,
)
from agu.storage import initialize_database


def test_market_limit_summary_api_returns_coverage_and_known_counts(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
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
                    "000001.SZ", "SZ", "MAIN", "NORMAL",
                    date(2020, 1, 1), datetime(2026, 12, 16, 8, tzinfo=UTC),
                    listing_date=date(1991, 4, 3),
                )
            ],
            source="fixture",
            batch_id="classification",
        )
        persist_price_limit_rules(
            connection,
            [
                PriceLimitRule(
                    "SZ", "MAIN", "NORMAL", date(2020, 1, 1), None,
                    Decimal("0.10"), 0, Decimal("0.01"), "fixture",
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
                    "000001.SZ", "2026-12-16", "10", "10.5", "9.9", "10",
                    1000, "10000", datetime(2026, 12, 16, 8, tzinfo=UTC),
                ),
                DailyBar(
                    "000001.SZ", "2026-12-17", "10.5", "11", "10.4", "11",
                    1200, "13200", datetime(2026, 12, 17, 8, tzinfo=UTC),
                ),
                DailyBar(
                    "000002.SZ", "2026-12-17", "10", "10.2", "9.8", "10",
                    800, "8000", datetime(2026, 12, 17, 8, tzinfo=UTC),
                ),
                DailyBar(
                    "000003.SZ", "2026-12-17", "10", "10.2", "9.8", "10",
                    700, "7000", datetime(2026, 12, 17, 10, tzinfo=UTC),
                ),
            ],
            source="fixture",
            batch_id="bars",
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/limits/summary",
        params={
            "trade_date": "2026-12-17",
            "asof": "2026-12-17T09:00:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["observed_count"] == 2
    assert payload["classified_count"] == 1
    assert payload["unknown_count"] == 1
    assert payload["limit_up_count"] == 1
    assert payload["coverage_pct"] == 50.0

    regime = client.get(
        "/api/v1/market-data/regime/summary",
        params={
            "index_id": "000001.SH",
            "trade_date": "2026-12-17",
            "asof": "2026-12-17T09:00:00+00:00",
        },
    )
    assert regime.status_code == 200
    assert regime.json()["phase"] == "insufficient_data"
    assert regime.json()["score"] is None

    ladder = client.get(
        "/api/v1/market-data/limits/ladder",
        params={
            "trade_date": "2026-12-17",
            "asof": "2026-12-17T09:00:00+00:00",
            "lookback_sessions": 2,
        },
    )
    assert ladder.status_code == 200
    assert ladder.json()["classified_instruments"] == 1
    assert ladder.json()["streak_unknown_count"] == 1
    assert ladder.json()["promotion_rate_pct"] is None

    review = client.get(
        "/api/v1/market-data/daily-review",
        params={
            "index_id": "000001.SH",
            "trade_date": "2026-12-17",
            "asof": "2026-12-17T09:00:00+00:00",
        },
    )
    assert review.status_code == 200
    review_payload = review.json()
    assert review_payload["trade_date"] == "2026-12-17"
    assert review_payload["regime"]["phase"] == "insufficient_data"
    assert review_payload["warnings"]
