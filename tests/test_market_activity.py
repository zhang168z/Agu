from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.market_activity import calculate_turnover_expansion
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def test_turnover_expansion_uses_matched_point_in_time_sessions(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    try:
        import_instruments(
            connection,
            [
                Instrument("600000.SH", "600000", "SH", "A", "stock", "active"),
                Instrument("600001.SH", "600001", "SH", "B", "stock", "active"),
                Instrument("600002.SH", "600002", "SH", "C", "stock", "active"),
            ],
            source="fixture",
            batch_id="instruments",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession("SH", date(2026, 12, 16), True),
                TradingSession("SH", date(2026, 12, 17), True, date(2026, 12, 16)),
            ],
            source="fixture",
            batch_id="calendar",
        )
        bars = [
            DailyBar("600000.SH", "2026-12-16", 10, 10, 10, 10, 100, 10000,
                     datetime(2026, 12, 16, 8, tzinfo=UTC)),
            DailyBar("600000.SH", "2026-12-17", 10, 10, 10, 10, 100, 12000,
                     datetime(2026, 12, 17, 8, tzinfo=UTC)),
            DailyBar("600001.SH", "2026-12-16", 10, 10, 10, 10, 100, 7000,
                     datetime(2026, 12, 16, 8, tzinfo=UTC)),
            DailyBar("600001.SH", "2026-12-17", 10, 10, 10, 10, 100, 8000,
                     datetime(2026, 12, 17, 8, tzinfo=UTC)),
            DailyBar("600002.SH", "2026-12-17", 10, 10, 10, 10, 100, 5000,
                     datetime(2026, 12, 17, 10, tzinfo=UTC)),
        ]
        ingest_daily_bars(
            connection, bars, source="fixture", batch_id="bars", batch_size=2
        )
        result = calculate_turnover_expansion(
            connection,
            date(2026, 12, 17),
            asof=datetime(2026, 12, 17, 9, tzinfo=UTC),
        )
        assert result.current_observed_instruments == 2
        assert result.matched_previous_bars == 2
        assert result.matched_turnover_instruments == 2
        assert result.turnover_coverage_pct == 100
        assert result.current_turnover == 20000
        assert result.previous_turnover == 17000
        assert result.expansion_pct is not None
        assert round(result.expansion_pct, 4) == Decimal("17.6471")
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/activity/turnover-expansion",
        params={
            "trade_date": "2026-12-17",
            "asof": "2026-12-17T09:00:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["matched_turnover_instruments"] == 2
    assert Decimal(payload["expansion_pct"]) == result.expansion_pct


def test_turnover_expansion_returns_no_ratio_without_previous_turnover(tmp_path: Path):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    try:
        result = calculate_turnover_expansion(
            connection,
            date(2026, 12, 17),
            asof=datetime(2026, 12, 17, 9, tzinfo=UTC),
        )
        assert result.current_observed_instruments == 0
        assert result.expansion_pct is None
        assert result.turnover_coverage_pct is None
    finally:
        connection.close()
