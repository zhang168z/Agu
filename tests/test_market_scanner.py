from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.market_scanner import MarketScanRequest, run_market_scan
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database
from agu.technical_screen import calculate_technical_screen


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def _bars(
    inst_id: str,
    closes: list[float],
    *,
    start: date = date(2026, 9, 1),
    volumes: list[int] | None = None,
    asof: datetime | None = None,
) -> list[DailyBar]:
    ts = asof or datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    return [
        DailyBar(
            instrument_id=inst_id,
            trade_date=start + timedelta(days=i),
            open=Decimal(f"{c - 0.1:.4f}"),
            high=Decimal(f"{c + 0.3:.4f}"),
            low=Decimal(f"{max(c - 0.3, 0.1):.4f}"),
            close=Decimal(f"{c:.4f}"),
            volume=volumes[i] if volumes is not None else 1000,
            turnover=Decimal("100000"),
            source_asof=ts,
        )
        for i, c in enumerate(closes)
    ]


def test_market_scanner_presets_filters_and_api(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    query_asof = datetime.now(UTC) + timedelta(minutes=1)
    try:
        import_instruments(
            db,
            [
                Instrument("600001.SH", "600001", "SH", "TrendUp", "stock", "active", asof),
                Instrument("000002.SZ", "000002", "SZ", "FallDown", "stock", "active", asof),
                Instrument("600003.SH", "600003", "SH", "ST Risk", "stock", "active", asof),
            ],
            source="fqgate",
            batch_id="inst1",
        )
        up_bars = _bars(
            "600001.SH",
            [100.0 + i * 1.0 for i in range(65)],
            volumes=[1000] * 64 + [2500],
            asof=asof,
        )
        down_bars = _bars("000002.SZ", [100.0 - i * 0.8 for i in range(65)], asof=asof)
        st_bars = _bars("600003.SH", [50.0 + i * 0.5 for i in range(65)], asof=asof)
        ingest_daily_bars(db, [*up_bars, *down_bars, *st_bars], source="fqgate", batch_id="bars1")

        idx_bars = [
            IndexBar(
                "000300.SH",
                b.trade_date,
                Decimal("4000"),
                Decimal("4020"),
                Decimal("3990"),
                Decimal("4000"),
                10000,
                Decimal("1000000"),
                asof,
            )
            for b in up_bars
        ]
        import_index_bars(db, idx_bars, source="fqgate", batch_id="idx1")

        end_date = up_bars[-1].trade_date
        trend = run_market_scan(
            db,
            MarketScanRequest(
                trade_date=end_date,
                asof=query_asof,
                preset="trend_momentum",
                exclude_st=True,
            ),
        )
        assert trend.excluded_st_count == 1
        assert [item.instrument_id for item in trend.items] == ["600001.SH"]
        assert trend.items[0].rs_20d_pct is not None and trend.items[0].rs_20d_pct > 0

        oversold = run_market_scan(
            db,
            MarketScanRequest(
                trade_date=end_date,
                asof=query_asof,
                preset="oversold_rebound",
            ),
        )
        assert [item.instrument_id for item in oversold.items] == ["000002.SZ"]

        vol_surge = run_market_scan(
            db,
            MarketScanRequest(
                trade_date=end_date,
                asof=query_asof,
                preset="volume_surge",
                min_volume_ratio_20=2.0,
            ),
        )
        assert [item.instrument_id for item in vol_surge.items] == ["600001.SH"]
    finally:
        db.close()

    client = TestClient(create_app(settings))
    resp = client.post(
        "/api/v1/market-data/screening/scan",
        json={
            "trade_date": end_date.isoformat(),
            "asof": query_asof.isoformat(),
            "preset": "breakout_20d",
            "exchanges": ["SH"],
            "exclude_st": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["matched_count"] == 1
    assert resp.json()["items"][0]["instrument_id"] == "600001.SH"

    bad = client.post(
        "/api/v1/market-data/screening/scan",
        json={
            "trade_date": end_date.isoformat(),
            "asof": "2026-12-20T09:00:00",
        },
    )
    assert bad.status_code == 422


def test_technical_screen_scales_without_large_unnest(tmp_path: Path) -> None:
    db = initialize_database(_settings(tmp_path))
    asof = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    end_date = date(2026, 12, 18)
    try:
        instruments = [
            Instrument(
                f"{600000 + i:06d}.SH",
                f"{600000 + i:06d}",
                "SH",
                f"Stock {i}",
                "stock",
                "active",
                asof,
                date(2015, 1, 1),
            )
            for i in range(5000)
        ]
        import_instruments(db, instruments, source="ref", batch_id="inst-5k")
        import_trading_calendar(
            db,
            [TradingSession("SH", end_date, True, date(2026, 12, 17), asof)],
            source="ref",
            batch_id="cal-5k",
        )
        import_instrument_classifications(
            db,
            [
                InstrumentClassification(
                    f"{600000 + i:06d}.SH",
                    "SH",
                    "MAIN",
                    "NORMAL",
                    date(2020, 1, 1),
                    asof,
                    date(2015, 1, 1),
                )
                for i in range(5000)
            ],
            source="ref",
            batch_id="cls-5k",
        )
        ingest_daily_bars(
            db,
            _bars("600000.SH", [10.0], start=end_date, asof=asof),
            source="ref",
            batch_id="bar-5k",
        )
        db.execute(
            "UPDATE instrument_master_versions SET ingested_at = ?",
            [datetime(2026, 12, 18, 7, 15)],
        )
        db.execute(
            "UPDATE trade_calendar_versions SET ingested_at = ?",
            [datetime(2026, 12, 18, 7, 15)],
        )
        db.execute(
            "UPDATE instrument_classifications SET ingested_at = ?",
            [datetime(2026, 12, 18, 7, 15)],
        )
        db.execute(
            "UPDATE daily_bar_versions SET ingested_at = ?",
            [datetime(2026, 12, 18, 7, 15)],
        )

        t0 = time.perf_counter()
        result = calculate_technical_screen(
            db,
            end_date,
            asof=datetime(2026, 12, 18, 9, 0, tzinfo=UTC),
            limit=20,
            lookback_sessions=60,
        )
        elapsed = time.perf_counter() - t0
        assert elapsed < 2.0
        assert result.universe_instruments == 5000
        assert result.observed_instruments == 1
    finally:
        db.close()
