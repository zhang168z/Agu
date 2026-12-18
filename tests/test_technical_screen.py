from datetime import UTC, date, datetime, timedelta
from pathlib import Path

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
from agu.technical_screen import calculate_technical_screen


def _weekdays(end: date, count: int) -> list[date]:
    values: list[date] = []
    current = end
    while len(values) < count:
        if current.weekday() < 5:
            values.append(current)
        current -= timedelta(days=1)
    return list(reversed(values))


def test_technical_screen_is_bounded_explainable_and_asof_safe(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    end_date = date(2026, 12, 18)
    sessions = _weekdays(end_date, 65)
    try:
        import_instruments(
            connection,
            [
                Instrument("600000.SH", "600000", "SH", "Trend", "stock", "active"),
                Instrument("600001.SH", "600001", "SH", "Short", "stock", "active"),
                Instrument("600002.SH", "600002", "SH", "Late", "stock", "active"),
            ],
            source="fixture",
            batch_id="instruments",
        )
        calendar = [
            TradingSession(
                "SH",
                session_date,
                True,
                sessions[index - 1] if index else None,
            )
            for index, session_date in enumerate(sessions)
        ]
        import_trading_calendar(
            connection, calendar, source="fixture", batch_id="calendar"
        )

        bars: list[DailyBar] = []
        for index, session_date in enumerate(sessions):
            close = 10 + index * 0.1
            bars.append(
                DailyBar(
                    "600000.SH",
                    session_date,
                    close,
                    close + 0.1,
                    close - 0.1,
                    close,
                    2000 if index == len(sessions) - 1 else 1000,
                    close * 1000,
                    datetime.combine(session_date, datetime.min.time(), UTC).replace(
                        hour=8
                    ),
                )
            )
            if index >= len(sessions) - 30:
                short_close = 12 + index * 0.02
                bars.append(
                    DailyBar(
                        "600001.SH",
                        session_date,
                        short_close,
                        short_close + 0.1,
                        short_close - 0.1,
                        short_close,
                        900,
                        short_close * 900,
                        datetime.combine(session_date, datetime.min.time(), UTC).replace(
                            hour=8
                        ),
                    )
                )
        bars.append(
            DailyBar(
                "600002.SH",
                end_date,
                10,
                10.2,
                9.8,
                10,
                1000,
                10000,
                datetime(2026, 12, 18, 10, tzinfo=UTC),
            )
        )
        ingest_daily_bars(
            connection,
            bars,
            source="fixture",
            batch_id="daily-bars",
            batch_size=37,
        )
        result = calculate_technical_screen(
            connection,
            end_date,
            asof=datetime(2026, 12, 18, 9, tzinfo=UTC),
            limit=10,
            lookback_sessions=120,
        )
        assert result.observed_instruments == 2
        assert result.eligible_instruments == 1
        assert result.excluded_instruments == 1
        strong = result.items[0]
        assert strong.instrument_id == "600000.SH"
        assert strong.quality_status == "ready"
        assert strong.score is not None and strong.score > 0
        assert strong.return_5d_pct is not None and strong.return_5d_pct > 0
        assert strong.return_20d_pct is not None and strong.return_20d_pct > 0
        assert strong.sma20 is not None and strong.sma60 is not None
        assert strong.rsi14 == 100
        assert strong.relative_volume20 == 2
        assert "rsi_overbought" in strong.risk_flags
        assert result.items[1].quality_status == "insufficient_history"
        assert result.items[1].score is None
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/screening/technical",
        params={
            "trade_date": end_date.isoformat(),
            "asof": "2026-12-18T09:00:00+00:00",
            "limit": 10,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["eligible_instruments"] == 1
    assert payload["universe_basis"].startswith("current instrument master")
    assert payload["items"][0]["instrument_id"] == "600000.SH"
