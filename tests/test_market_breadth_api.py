from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def make_settings(data_dir: Path) -> Settings:
    return Settings(data_dir, "INFO", 1, "512MB", 1, 1)


def seed_breadth_fixture(connection):
    asof = datetime(2026, 12, 16, 16, 0, tzinfo=UTC)
    instruments = [
        Instrument("600000.SH", "600000", "SSE", "A", "stock", "active", asof),
        Instrument("000001.SZ", "000001", "SZSE", "B", "stock", "active", asof),
        Instrument("600001.SH", "600001", "SSE", "C", "stock", "active", asof),
    ]
    import_instruments(
        connection, instruments, source="fixture", batch_id="breadth-instruments"
    )
    sessions = [
        TradingSession("SSE", date(2026, 12, 15), True),
        TradingSession("SSE", date(2026, 12, 16), True, date(2026, 12, 15)),
        TradingSession("SZSE", date(2026, 12, 15), True),
        TradingSession("SZSE", date(2026, 12, 16), True, date(2026, 12, 15)),
    ]
    import_trading_calendar(
        connection, sessions, source="fixture", batch_id="breadth-calendar"
    )
    rows = []
    for instrument_id, previous, current in (
        ("600000.SH", "10", "11"),
        ("000001.SZ", "20", "19"),
        ("600001.SH", "5", "5"),
    ):
        rows.extend(
            [
                DailyBar(
                    instrument_id, date(2026, 12, 15), previous, previous,
                    previous, previous, 1000, source_asof=datetime(2026, 12, 15, 16, tzinfo=UTC),
                ),
                DailyBar(
                    instrument_id, date(2026, 12, 16), current, current,
                    current, current, 1000, source_asof=asof,
                ),
            ]
        )
    ingest_daily_bars(
        connection, rows, source="fixture", batch_id="breadth-bars", batch_size=100
    )


def test_breadth_api_returns_point_in_time_advance_decline_counts(tmp_path: Path):
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    try:
        seed_breadth_fixture(connection)
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/breadth",
        params={
            "trade_date": "2026-12-16",
            "asof": "2026-12-16T16:30:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["observed_count"] == 3
    assert payload["advancers"] == 1
    assert payload["decliners"] == 1
    assert payload["unchanged"] == 1
    assert payload["missing_previous_count"] == 0
    assert payload["advance_ratio_pct"] == pytest.approx(100 / 3)


def test_breadth_api_requires_timezone_aware_cutoff(tmp_path: Path):
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    connection.close()
    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/breadth",
        params={"trade_date": "2026-12-16", "asof": "2026-12-16T16:30:00"},
    )
    assert response.status_code == 422

def test_breadth_api_excludes_snapshots_not_available_at_cutoff(tmp_path: Path):
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    try:
        seed_breadth_fixture(connection)
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/breadth",
        params={
            "trade_date": "2026-12-16",
            "asof": "2026-12-16T15:30:00+00:00",
        },
    )
    assert response.status_code == 200
    assert response.json()["observed_count"] == 0
