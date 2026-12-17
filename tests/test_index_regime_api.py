from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.main import create_app
from agu.storage import initialize_database


def test_index_regime_calculates_point_in_time_trend_metrics(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        start = date(2026, 10, 1)
        bars = [
            IndexBar(
                "000001.SH",
                start + timedelta(days=offset),
                3000 + offset * 2,
                3001 + offset * 2,
                2999 + offset * 2,
                3000 + offset * 2,
                100000,
                "1000000000",
                datetime(2026, 12, 17, 16, tzinfo=UTC),
            )
            for offset in range(60)
        ]
        import_index_bars(
            db, bars, source="fixture", batch_id="regime-bars", batch_size=20
        )
        import_index_bars(
            db,
            [
                IndexBar(
                    "000001.SH",
                    date(2026, 12, 17),
                    4000, 4001, 3999, 4000, 100000, "1000000000",
                    datetime(2026, 12, 17, 18, tzinfo=UTC),
                )
            ],
            source="fixture",
            batch_id="future-regime-bar",
        )
    finally:
        db.close()

    response = TestClient(create_app(settings)).get(
        "/api/v1/market-data/indices/regime",
        params={
            "index_id": "000001.SH",
            "trade_date": "2026-12-17",
            "asof": "2026-12-17T17:00:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["observed_bars"] == 60
    assert payload["latest_trade_date"] == "2026-11-29"
    assert payload["return_5d_pct"] > 0
    assert payload["return_20d_pct"] > 0
    assert payload["sma60"] is not None
    assert payload["annualized_volatility_20d_pct"] is not None
    assert payload["annualized_volatility_20d_pct"] >= 0
    assert payload["trend_signal"] == "above_moving_averages"


def test_index_regime_reports_insufficient_history(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        import_index_bars(
            db,
            [
                IndexBar(
                    "000001.SH", date(2026, 12, 16), 3900, 3920, 3890, 3910,
                    100000, "1234567890", datetime(2026, 12, 16, 16, tzinfo=UTC),
                )
            ],
            source="fixture",
            batch_id="short-regime",
        )
    finally:
        db.close()

    response = TestClient(create_app(settings)).get(
        "/api/v1/market-data/indices/regime",
        params={
            "index_id": "000001.SH",
            "trade_date": "2026-12-16",
            "asof": "2026-12-16T17:00:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["observed_bars"] == 1
    assert payload["return_5d_pct"] is None
    assert payload["sma20"] is None
    assert payload["trend_signal"] == "insufficient_history"
