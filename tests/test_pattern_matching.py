from datetime import UTC, date, datetime, timedelta
from math import cos, sin
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.pattern_matching import find_similar_patterns
from agu.pattern_samples import create_chart_sample
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def _weekdays(end: date, count: int) -> list[date]:
    values: list[date] = []
    current = end
    while len(values) < count:
        if current.weekday() < 5:
            values.append(current)
        current -= timedelta(days=1)
    return list(reversed(values))


def _series(instrument_id: str, sessions: list[date]) -> list[DailyBar]:
    result: list[DailyBar] = []
    close = 10.0
    for index, session in enumerate(sessions):
        change = 0.004 * sin(index * 0.63) + 0.002 * cos(index * 0.27)
        open_price = close * (1 + 0.001 * cos(index * 0.41))
        next_close = close * (1 + change)
        high = max(open_price, next_close) * 1.012
        low = min(open_price, next_close) * 0.988
        volume = 1000 + (index % 11) * 130
        result.append(
            DailyBar(
                instrument_id,
                session,
                open_price,
                high,
                low,
                next_close,
                volume,
                next_close * volume,
                datetime.combine(session, datetime.min.time(), UTC).replace(hour=8),
            )
        )
        close = next_close
    return result


def _insert_sample(connection, sample_id: str, instrument_id: str, trade_date: date):
    return create_chart_sample(
        connection,
        sample_id=sample_id,
        instrument_id=instrument_id,
        trade_date=trade_date,
        timeframe="daily",
        label="preferred",
        image_relpath=f"chart_samples/{sample_id}.png",
        original_filename="sample.png",
        content_type="image/png",
        image_sha256="a" * 64,
        file_size_bytes=64,
        notes=None,
        tags=["breakout"],
    )


def test_similar_pattern_scan_matches_shape_and_excludes_overlapping_sample(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    sessions = _weekdays(date(2026, 12, 18), 100)
    sample_date = sessions[70]
    reference_asof = datetime.now(UTC)
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH", "600000", "SH", "Sample", "stock", "active",
                    reference_asof,
                ),
                Instrument(
                    "600001.SH", "600001", "SH", "Peer", "stock", "active",
                    reference_asof,
                ),
            ],
            source="fixture",
            batch_id="instruments",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    session,
                    True,
                    sessions[index - 1] if index else None,
                    reference_asof,
                )
                for index, session in enumerate(sessions)
            ],
            source="fixture",
            batch_id="calendar",
        )
        bars = _series("600000.SH", sessions) + _series("600001.SH", sessions)
        ingest_daily_bars(
            connection,
            bars,
            source="fixture",
            batch_id="bars",
            batch_size=73,
        )
        asof = datetime.now(UTC) + timedelta(days=1)
        original_peer_bar = next(
            item for item in bars
            if item.instrument_id == "600001.SH" and item.trade_date == sample_date
        )
        future_revision = DailyBar(
            original_peer_bar.instrument_id,
            original_peer_bar.trade_date,
            original_peer_bar.open,
            float(original_peer_bar.high) * 1.2,
            original_peer_bar.low,
            float(original_peer_bar.close) * 1.1,
            original_peer_bar.volume,
            original_peer_bar.turnover,
            asof + timedelta(days=1),
        )
        ingest_daily_bars(
            connection,
            [future_revision],
            source="future-revision",
            batch_id="future-revision",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    sample_date,
                    False,
                    sessions[69],
                    asof + timedelta(days=1),
                )
            ],
            source="future-calendar-revision",
            batch_id="future-calendar-revision",
        )
        connection.execute(
            "UPDATE instrument_master SET name='Future Peer Name' "
            "WHERE instrument_id='600001.SH'"
        )
        _insert_sample(connection, "sample-1", "600000.SH", sample_date)

        result = find_similar_patterns(
            connection,
            sample_id="sample-1",
            asof=asof,
            lookback_sessions=120,
            limit=20,
        )
        assert result.sample_label == "preferred"
        assert result.window_sessions == 20
        assert result.candidates_scanned > 0
        assert result.matches
        assert all(
            not (
                item.instrument_id == "600000.SH"
                and item.start_date <= sample_date <= item.end_date
            )
            for item in result.matches
        )
        peer = next(item for item in result.matches if item.instrument_id == "600001.SH")
        assert peer.name == "Peer"
        assert peer.start_date == sessions[50]
        assert peer.end_date == sessions[70]
        assert peer.similarity_pct > 99.9
    finally:
        connection.close()


def test_similar_pattern_api_requires_sample_metadata_and_returns_matches(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    sessions = _weekdays(date(2026, 12, 18), 80)
    reference_asof = datetime.now(UTC)
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH", "600000", "SH", "Sample", "stock", "active",
                    reference_asof,
                ),
                Instrument(
                    "600001.SH", "600001", "SH", "Peer", "stock", "active",
                    reference_asof,
                ),
            ],
            source="fixture",
            batch_id="instruments",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    session,
                    True,
                    sessions[index - 1] if index else None,
                    reference_asof,
                )
                for index, session in enumerate(sessions)
            ],
            source="fixture",
            batch_id="calendar",
        )
        ingest_daily_bars(
            connection,
            _series("600000.SH", sessions) + _series("600001.SH", sessions),
            source="fixture",
            batch_id="bars",
        )
        _insert_sample(connection, "api-sample", "600000.SH", sessions[60])
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    asof = datetime.now(UTC) + timedelta(days=1)
    response = client.get(
        "/api/v1/patterns/samples/api-sample/similar",
        params={
            "asof": asof.isoformat(),
            "lookback_sessions": 120,
            "regime_index_id": "000001.SH",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["sample_id"] == "api-sample"
    assert payload["method"] == "scaled_ohlcv_weighted_rms_v1"
    assert payload["limitations"]
    assert payload["matches"]
    forward = payload["forward_evaluation"]
    assert forward["horizons"] == [5, 10, 20, 60]
    assert len(forward["outcomes"]) == len(payload["matches"])
    assert [item["horizon_sessions"] for item in forward["summaries"]] == [5, 10, 20, 60]
    assert any("source_asof" in item for item in forward["limitations"])
    assert (
        forward["non_overlapping_match_count"] + forward["overlap_excluded_count"]
        == len(payload["matches"])
    )
    assert len(forward["non_overlapping_summaries"]) == 4
    assert forward["regime_unavailable_matches"] == (
        forward["non_overlapping_match_count"]
    )
    assert forward["regime_coverage_pct"] == 0.0
    assert forward["regime_index_id"] == "000001.SH"
    assert all(item["observations"] <= len(payload["matches"]) for item in forward["summaries"])


def test_similar_pattern_rejects_non_daily_sample_and_invalid_asof(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    sessions = _weekdays(date(2026, 12, 18), 30)
    reference_asof = datetime.now(UTC)
    try:
        import_instruments(
            connection,
            [Instrument(
                    "600000.SH", "600000", "SH", "Sample", "stock", "active",
                    reference_asof,
                )],
            source="fixture",
            batch_id="instruments",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    session,
                    True,
                    sessions[index - 1] if index else None,
                    reference_asof,
                )
                for index, session in enumerate(sessions)
            ],
            source="fixture",
            batch_id="calendar",
        )
        _insert_sample(connection, "weekly-sample", "600000.SH", sessions[-1])
        connection.execute(
            "UPDATE chart_samples SET timeframe='weekly' WHERE sample_id='weekly-sample'"
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    bad_asof = client.get(
        "/api/v1/patterns/samples/weekly-sample/similar",
        params={"asof": "2026-12-18T09:00:00"},
    )
    assert bad_asof.status_code == 422
    non_daily = client.get(
        "/api/v1/patterns/samples/weekly-sample/similar",
        params={"asof": "2026-12-18T09:00:00+00:00"},
    )
    assert non_daily.status_code == 422
