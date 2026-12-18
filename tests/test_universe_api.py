from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def make_settings(data_dir: Path) -> Settings:
    return Settings(
        data_dir=data_dir,
        log_level="INFO",
        max_workers=1,
        duckdb_memory_limit="512MB",
        duckdb_threads=1,
        min_free_disk_gb=1,
    )


def test_point_in_time_universe_endpoint_returns_event_date_members(tmp_path):
    settings = make_settings(tmp_path / "market-data")
    connection = initialize_database(settings)
    trade_date = date(2026, 12, 18)
    available_at = datetime(2026, 12, 18, 6, 30, tzinfo=UTC)
    cutoff = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH", "600000", "SH", "Alpha", "stock", "active",
                    datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="universe-master",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH", trade_date, True, date(2026, 12, 17), available_at
                )
            ],
            source="fixture",
            batch_id="universe-calendar",
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    "600000.SH", "SH", "MAIN", "NORMAL",
                    date(2020, 1, 1), available_at, date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="universe-classification",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = ?",
            [available_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = ?",
            [available_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = ?",
            [available_at.replace(tzinfo=None)],
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/universe/point-in-time",
        params={"trade_date": trade_date.isoformat(), "asof": cutoff.isoformat()},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["eligible_count"] == 1
    assert payload["classification_coverage_pct"] == 100.0
    assert payload["universe_basis"].startswith("event-date effective listing/delisting")
    assert payload["items"][0]["instrument_id"] == "600000.SH"
    assert payload["items"][0]["board"] == "MAIN"


def test_point_in_time_universe_endpoint_rejects_future_asof(tmp_path):
    settings = make_settings(tmp_path / "market-data")
    connection = initialize_database(settings)
    connection.close()
    client = TestClient(create_app(settings))

    response = client.get(
        "/api/v1/universe/point-in-time",
        params={
            "trade_date": "2026-12-18",
            "asof": "2026-12-19T00:00:00+00:00",
        },
    )

    assert response.status_code == 422
    assert "on or before trade_date" in response.json()["detail"]
