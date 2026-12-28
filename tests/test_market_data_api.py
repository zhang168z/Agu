from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.reference_data import AdjustmentFactor, import_adjustment_factors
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


def test_market_data_api_requires_initialized_storage(tmp_path: Path) -> None:
    client = TestClient(create_app(make_settings(tmp_path / "missing")))
    response = client.get("/api/v1/market-data/summary")
    assert response.status_code == 409


def test_market_data_summary_and_daily_bars_are_read_only_queries(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    try:
        ingest_daily_bars(
            connection,
            [
                DailyBar(
                    instrument_id="600000.SH",
                    trade_date="2026-12-16",
                    open="10",
                    high="11",
                    low="9",
                    close="10.5",
                    volume=1000,
                    turnover="10500",
                    source_asof=datetime.fromisoformat("2026-12-17T08:00:00+00:00"),
                )
            ],
            source="fixture",
            batch_id="market-api-fixture",
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    summary = client.get("/api/v1/market-data/summary")
    assert summary.status_code == 200
    payload = summary.json()
    assert payload["row_counts"]["daily_bars"] == 1
    assert payload["daily_bars_start"] == "2026-12-16"
    assert payload["daily_bars_end"] == "2026-12-16"
    assert payload["latest_trade_date"] == "2026-12-16"
    assert payload["latest_source_asof"] is not None
    assert payload["instrument_coverage"]["covered_daily_bar_instruments"] == 1
    assert payload["instrument_coverage"]["is_sample_pool"] is True

    bars = client.get(
        "/api/v1/market-data/daily-bars",
        params={"instrument_id": "600000.SH", "limit": 10},
    )
    assert bars.status_code == 200
    assert bars.json()["count"] == 1
    assert bars.json()["items"][0]["close"] == "10.500000"



def test_adjustment_factor_history_api_returns_provider_scoped_point_in_time_rows(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path / "data")
    connection = initialize_database(settings)
    published_at = datetime.now(UTC) - timedelta(minutes=5)
    try:
        import_adjustment_factors(
            connection,
            [
                AdjustmentFactor(
                    "600000.SH",
                    published_at.date(),
                    "1.25",
                    published_at,
                )
            ],
            source="provider-a",
            batch_id="adjustment-api-a",
        )
        import_adjustment_factors(
            connection,
            [
                AdjustmentFactor(
                    "600000.SH",
                    published_at.date(),
                    "8.88",
                    published_at,
                )
            ],
            source="provider-b",
            batch_id="adjustment-api-b",
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/adjustment-factors/asof",
        params=[
            ("source", "provider-a"),
            ("asof", (datetime.now(UTC) + timedelta(days=1)).isoformat()),
            ("instrument_ids", "600000.SH"),
            ("start_date", published_at.date().isoformat()),
            ("end_date", published_at.date().isoformat()),
        ],
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["source"] == "provider-a"
    assert payload["items"][0]["adj_factor"] == "1.250000000000"


def test_adjustment_factor_history_api_requires_timezone_and_valid_date_range(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path / "data")
    initialize_database(settings).close()
    client = TestClient(create_app(settings))
    base = {
        "source": "provider-a",
        "instrument_ids": "600000.SH",
        "start_date": "2026-12-18",
        "end_date": "2026-12-18",
    }
    naive = client.get(
        "/api/v1/market-data/adjustment-factors/asof",
        params={**base, "asof": "2026-12-18T08:00:00"},
    )
    assert naive.status_code == 422
    reversed_range = client.get(
        "/api/v1/market-data/adjustment-factors/asof",
        params={
            **base,
            "start_date": "2026-12-19",
            "end_date": "2026-12-18",
            "asof": "2026-12-18T08:00:00+00:00",
        },
    )
    assert reversed_range.status_code == 422
