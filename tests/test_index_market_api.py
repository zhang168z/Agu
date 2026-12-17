from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.main import create_app
from agu.storage import initialize_database


def test_index_bar_import_and_read_api(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        count = import_index_bars(
            db,
            [
                IndexBar(
                    "000001.SH", date(2026, 12, 16), "3900", "3920",
                    "3890", "3910", 100000, "1234567890",
                    datetime(2026, 12, 16, 16, tzinfo=UTC),
                )
            ],
            source="fixture",
            batch_id="index-bars",
        )
        assert count == 1
    finally:
        db.close()

    response = TestClient(create_app(settings)).get(
        "/api/v1/market-data/indices/daily-bars",
        params={"index_id": "000001.SH"},
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["close"] == "3910.000000"


def test_index_bar_rejects_invalid_ohlc_and_records_failed_batch(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        import pytest

        with pytest.raises(ValueError, match="high"):
            import_index_bars(
                db,
                [IndexBar("000001.SH", date(2026, 12, 16), 3900, 3800, 3890, 3910, 1)],
                source="fixture",
                batch_id="bad-index",
            )
        assert db.execute(
            "SELECT status FROM data_batches WHERE batch_id='bad-index'"
        ).fetchone()[0] == "failed"
    finally:
        db.close()


def test_market_activity_reports_turnover_coverage(tmp_path: Path):
    from datetime import UTC, date, datetime

    from agu.ingestion import DailyBar, ingest_daily_bars
    from agu.reference_data import Instrument, TradingSession, import_instruments, import_trading_calendar

    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        asof = datetime(2026, 12, 16, 16, tzinfo=UTC)
        import_instruments(
            db,
            [Instrument("600000.SH", "600000", "SSE", "Fixture", "stock", "active", asof)],
            source="fixture",
            batch_id="activity-instrument",
        )
        import_trading_calendar(
            db,
            [TradingSession("SSE", date(2026, 12, 16), True)],
            source="fixture",
            batch_id="activity-calendar",
        )
        ingest_daily_bars(
            db,
            [DailyBar("600000.SH", date(2026, 12, 16), 10, 11, 9, 10, 100, "1000", asof)],
            source="fixture",
            batch_id="activity-bars",
        )
    finally:
        db.close()

    response = TestClient(create_app(settings)).get(
        "/api/v1/market-data/activity",
        params={"trade_date": "2026-12-16", "asof": "2026-12-16T17:00:00+00:00"},
    )
    assert response.status_code == 200
    assert response.json()["observed_instruments"] == 1
    assert response.json()["turnover_coverage_pct"] == 100
    assert response.json()["total_turnover"] == "1000.0000"
