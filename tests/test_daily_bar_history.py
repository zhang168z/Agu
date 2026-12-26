from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.daily_bar_history import query_daily_bars_asof
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.storage import initialize_database


def _bar(close: str, asof: str) -> DailyBar:
    return DailyBar(
        instrument_id="600000.SH",
        trade_date="2026-12-16",
        open="10.00",
        high="12.00",
        low="9.00",
        close=close,
        volume=1000,
        turnover="10500.00",
        source_asof=datetime.fromisoformat(asof),
    )


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_point_in_time_query_selects_latest_source_version_at_cutoff(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        ingest_daily_bars(
            connection,
            [_bar("10.50", "2026-12-17T08:00:00+00:00")],
            source="provider-a",
            batch_id="a-old",
        )
        ingest_daily_bars(
            connection,
            [_bar("11.00", "2026-12-17T10:00:00+00:00")],
            source="provider-a",
            batch_id="a-new",
        )
        ingest_daily_bars(
            connection,
            [_bar("9.80", "2026-12-17T10:00:00+00:00")],
            source="provider-b",
            batch_id="b-new",
        )
        connection.execute(
            "UPDATE daily_bar_versions SET ingested_at = source_asof"
        )
        ingest_daily_bars(
            connection,
            [_bar("10.80", "2026-12-17T09:00:00+00:00")],
            source="provider-a",
            batch_id="late-arrival",
        )
        early = query_daily_bars_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 12, 17, 9, tzinfo=UTC),
        )
        later = query_daily_bars_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 12, 17, 11, tzinfo=UTC),
        )
        other_source = query_daily_bars_asof(
            connection,
            source="provider-b",
            asof=datetime(2026, 12, 17, 11, tzinfo=UTC),
        )
        assert early.items[0].close == 10.5
        assert later.items[0].close == 11
        assert later.ambiguous_keys == 0
        assert str(other_source.items[0].close) == "9.800000"
    finally:
        connection.close()


def test_latest_same_timestamp_conflict_is_excluded_and_counted(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        ingest_daily_bars(
            connection,
            [
                _bar("10.50", "2026-12-17T08:00:00+00:00"),
                _bar("10.60", "2026-12-17T09:00:00+00:00"),
                _bar("10.70", "2026-12-17T09:00:00+00:00"),
            ],
            source="provider-a",
            batch_id="conflicting-feed",
        )
        connection.execute(
            "UPDATE daily_bar_versions SET ingested_at = source_asof"
        )
        result = query_daily_bars_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 12, 17, 10, tzinfo=UTC),
        )
        assert result.items == ()
        assert result.ambiguous_keys == 1
    finally:
        connection.close()


def test_daily_bar_asof_api_requires_timezone_and_exposes_source_history(tmp_path: Path):
    settings = _settings(tmp_path)
    connection = initialize_database(settings)
    try:
        ingest_daily_bars(
            connection,
            [_bar("10.50", "2026-12-17T08:00:00+00:00")],
            source="provider-a",
            batch_id="api-feed",
        )
        connection.execute(
            "UPDATE daily_bar_versions SET ingested_at = source_asof"
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/daily-bars/asof",
        params={
            "source": "provider-a",
            "asof": "2026-12-17T09:00:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["ambiguous_keys"] == 0
    assert payload["history_basis"].startswith("append-only")
    assert payload["items"][0]["close"] == "10.500000"

    naive = client.get(
        "/api/v1/market-data/daily-bars/asof",
        params={"source": "provider-a", "asof": "2026-12-17T09:00:00"},
    )
    assert naive.status_code == 422
