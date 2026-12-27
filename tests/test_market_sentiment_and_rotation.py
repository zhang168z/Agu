from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.market_sentiment import calculate_indices_overview, calculate_sentiment_trend
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.sector_data import (
    Sector,
    SectorBar,
    SectorMembership,
    import_sector_bars,
    import_sector_memberships,
    import_sectors,
)
from agu.sector_rotation import calculate_sector_rotation
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_indices_overview_and_sentiment_trend(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    start = date(2026, 11, 1)
    sessions = [start + timedelta(days=i) for i in range(25)]
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    try:
        idx_bars: list[IndexBar] = []
        for idx_id, slope in (("000001.SH", 1.0), ("000300.SH", 0.5), ("399006.SZ", 2.0)):
            for i, d in enumerate(sessions):
                c = 100.0 + i * slope
                idx_bars.append(
                    IndexBar(idx_id, d, Decimal(f"{c:.2f}"), Decimal(f"{c + 1:.2f}"),
                             Decimal(f"{c - 1:.2f}"), Decimal(f"{c:.2f}"), 1000, Decimal("10000"),
                             asof)
                )
        import_index_bars(db, idx_bars, source="fqgate", batch_id="idx1")

        import_instruments(
            db,
            [
                Instrument("600000.SH", "600000", "SH", "A", "stock", "active", asof),
                Instrument("600001.SH", "600001", "SH", "B", "stock", "active", asof),
            ],
            source="fqgate",
            batch_id="inst1",
        )
        import_trading_calendar(
            db,
            [
                TradingSession("SH", d, True, sessions[i - 1] if i > 0 else None, asof)
                for i, d in enumerate(sessions)
            ],
            source="fqgate",
            batch_id="cal1",
        )
        bars: list[DailyBar] = []
        for i, d in enumerate(sessions):
            p_a = 10.0 * (1.06 ** i)
            p_b = 20.0 * (0.94 ** i)
            bars.append(
                DailyBar("600000.SH", d, Decimal(f"{p_a:.4f}"), Decimal(f"{p_a + 0.1:.4f}"),
                         Decimal(f"{p_a - 0.1:.4f}"), Decimal(f"{p_a:.4f}"), 1000,
                         Decimal("100000"), asof)
            )
            bars.append(
                DailyBar("600001.SH", d, Decimal(f"{p_b:.4f}"), Decimal(f"{p_b + 0.1:.4f}"),
                         Decimal(f"{p_b - 0.1:.4f}"), Decimal(f"{p_b:.4f}"), 1000,
                         Decimal("200000"), asof)
            )
        ingest_daily_bars(db, bars, source="fqgate", batch_id="bars1")

        overview = calculate_indices_overview(
            db, sessions[-1], asof=asof + timedelta(hours=1)
        )
        assert overview.bullish_count == 3
        assert overview.unavailable_count == 1
        assert overview.style_divergence.style_bias == "growth_led"
        assert overview.style_divergence.growth_vs_large_5d_pct is not None
        assert overview.style_divergence.growth_vs_large_5d_pct > 0

        trend = calculate_sentiment_trend(
            db, sessions[-1], asof=asof + timedelta(hours=1), lookback_sessions=10
        )
        assert trend.sessions_count == 10
        assert trend.latest_advance_ratio_pct == 50.0
        assert trend.items[-1].up_5pct_count == 1
        assert trend.items[-1].down_5pct_count == 1
        assert trend.items[-1].net_strong_count == 0
        assert trend.items[-1].total_turnover == Decimal("300000")
    finally:
        db.close()

    client = TestClient(create_app(settings))
    r_ov = client.get(
        "/api/v1/market-data/indices/overview",
        params={"trade_date": sessions[-1].isoformat(), "asof": "2026-12-20T09:00:00+00:00"},
    )
    assert r_ov.status_code == 200
    assert r_ov.json()["style_divergence"]["style_bias"] == "growth_led"

    r_tr = client.get(
        "/api/v1/market-data/sentiment/trend",
        params={"trade_date": sessions[-1].isoformat(), "asof": "2026-12-20T09:00:00+00:00"},
    )
    assert r_tr.status_code == 200
    assert r_tr.json()["sessions_count"] == 20

    r_bad = client.get(
        "/api/v1/market-data/sentiment/trend",
        params={"trade_date": sessions[-1].isoformat(), "asof": "2026-12-20T09:00:00"},
    )
    assert r_bad.status_code == 422


def test_enriched_sector_rotation_stages_rs_and_sorting(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    start = date(2026, 11, 1)
    asof = datetime.now(UTC) + timedelta(minutes=1)
    try:
        import_sectors(
            db,
            [
                Sector("LEAD", "领涨行业", "industry", asof),
                Sector("IMP", "改善概念", "concept", asof),
            ],
            source="fixture",
            batch_id="s1",
        )
        import_sector_memberships(
            db,
            [SectorMembership("LEAD", "600000.SH", date(2026, 1, 1), None, asof)],
            source="fixture",
            batch_id="m1",
        )
        bars: list[SectorBar] = []
        for i in range(21):
            d = start + timedelta(days=i)
            lead_c = 100 + i * 2
            imp_c = 100 - i if i < 15 else 85 + (i - 15) * 2
            bars.append(SectorBar("LEAD", d, lead_c, lead_c + 1, lead_c - 1, lead_c, 1000,
                                  "1000000", asof))
            bars.append(SectorBar("IMP", d, imp_c, imp_c + 1, imp_c - 1, imp_c, 1000,
                                  "500000", asof))
        import_sector_bars(db, bars, source="fixture", batch_id="sb1")

        idx_bars = [
            IndexBar("000300.SH", start + timedelta(days=i), 100 + i, 101 + i, 99 + i,
                     100 + i, 1000, "1000000", asof)
            for i in range(21)
        ]
        import_index_bars(db, idx_bars, source="fixture", batch_id="idx-b")

        result = calculate_sector_rotation(
            db,
            start + timedelta(days=20),
            asof=asof + timedelta(minutes=1),
            sort_by="rs_5d_pct",
            benchmark_index_id="000300.SH",
        )
        by_id = {item.sector_id: item for item in result.items}
        assert by_id["LEAD"].rotation_stage == "leading"
        assert by_id["IMP"].rotation_stage == "improving"
        assert by_id["LEAD"].return_1d_pct is not None
        assert by_id["LEAD"].return_10d_pct is not None
        assert by_id["LEAD"].rs_5d_pct is not None
        assert by_id["LEAD"].turnover_ratio_5d == 1.0
        assert by_id["LEAD"].rank_5d is not None and by_id["LEAD"].rank_20d == 1

        filtered = calculate_sector_rotation(
            db,
            start + timedelta(days=20),
            asof=asof + timedelta(minutes=1),
            sector_type="concept",
        )
        assert [item.sector_id for item in filtered.items] == ["IMP"]
    finally:
        db.close()

    client = TestClient(create_app(settings))
    resp = client.get(
        "/api/v1/market-data/sectors/rotation",
        params={
            "trade_date": (start + timedelta(days=20)).isoformat(),
            "asof": (asof + timedelta(minutes=1)).isoformat(),
            "sort_by": "invalid_key",
        },
    )
    assert resp.status_code == 422
