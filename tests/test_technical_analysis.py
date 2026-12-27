from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.reference_data import Instrument, import_instruments
from agu.storage import initialize_database
from agu.technical_analysis import (
    TechnicalIndicatorPoint,
    _dedupe_levels,
    _detect_signals,
    _extract_support_resistance,
    calculate_technical_analysis,
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def _make_daily_series(
    instrument_id: str,
    closes: list[float],
    *,
    start: date = date(2026, 7, 1),
    volumes: list[int] | None = None,
    asof: datetime | None = None,
    spread: float = 0.5,
) -> list[DailyBar]:
    ts = asof or datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    bars: list[DailyBar] = []
    for idx, close in enumerate(closes):
        d = start + timedelta(days=idx)
        vol = volumes[idx] if volumes is not None else 1000
        bars.append(
            DailyBar(
                instrument_id=instrument_id,
                trade_date=d,
                open=Decimal(f"{close - 0.1:.4f}"),
                high=Decimal(f"{close + spread:.4f}"),
                low=Decimal(f"{max(close - spread, 0.1):.4f}"),
                close=Decimal(f"{close:.4f}"),
                volume=vol,
                turnover=Decimal(f"{close * vol:.2f}"),
                source_asof=ts,
            )
        )
    return bars


def _pt(
    idx: int,
    *,
    open_p: float,
    high: float,
    low: float,
    close: float,
    volume: int = 1000,
    ma5: float | None = None,
    ma10: float | None = None,
    ma20: float | None = None,
    ma60: float | None = None,
    macd_dif: float | None = None,
    macd_dea: float | None = None,
    kdj_k: float | None = None,
    kdj_d: float | None = None,
    rsi14: float | None = None,
    boll_upper: float | None = None,
    boll_lower: float | None = None,
    boll_bw: float | None = None,
    vol_ratio: float | None = None,
    change_pct: float | None = 1.0,
) -> TechnicalIndicatorPoint:
    return TechnicalIndicatorPoint(
        trade_date=date(2026, 10, 1) + timedelta(days=idx),
        open=open_p,
        high=high,
        low=low,
        close=close,
        volume=volume,
        turnover=None,
        change_pct=change_pct,
        ma5=ma5,
        ma10=ma10,
        ma20=ma20,
        ma60=ma60,
        macd_dif=macd_dif,
        macd_dea=macd_dea,
        macd_hist=None if macd_dif is None or macd_dea is None else 2.0 * (macd_dif - macd_dea),
        rsi14=rsi14,
        kdj_k=kdj_k,
        kdj_d=kdj_d,
        kdj_j=None if kdj_k is None or kdj_d is None else 3.0 * kdj_k - 2.0 * kdj_d,
        boll_upper=boll_upper,
        boll_mid=None,
        boll_lower=boll_lower,
        boll_bandwidth_pct=boll_bw,
        atr14=None,
        atr14_pct=None,
        vol_ma5=None,
        vol_ma20=None,
        volume_ratio_20=vol_ratio,
    )


def test_indicator_math_warmup_and_exact_values(tmp_path: Path) -> None:
    db = initialize_database(_settings(tmp_path))
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    try:
        import_instruments(
            db,
            [Instrument("600519.SH", "600519", "SH", "贵州茅台", "stock", "active", asof)],
            source="fqgate",
            batch_id="inst1",
        )
        closes = [100.0 + i for i in range(70)]
        volumes = [1000] * 69 + [2500]
        bars = _make_daily_series("600519.SH", closes, volumes=volumes, asof=asof)
        ingest_daily_bars(db, bars, source="fqgate", batch_id="bars1")

        last_date = bars[-1].trade_date
        result = calculate_technical_analysis(
            db,
            "600519.SH",
            last_date,
            asof=datetime.now(UTC) + timedelta(minutes=1),
            lookback_sessions=120,
            benchmark_index_id=None,
        )
        assert result.data_quality == "ready"
        assert result.observed_bars == 70
        assert result.ambiguous_keys == 0

        # Warmup bars must be None, never zero-filled.
        assert result.series[0].ma5 is None
        assert result.series[3].ma5 is None
        assert result.series[4].ma5 == 102.0
        assert result.series[13].rsi14 is None
        assert result.series[14].rsi14 == 100.0
        assert result.series[24].macd_dif is None
        assert result.series[25].macd_dif is not None
        assert result.series[7].kdj_k is None
        assert result.series[8].kdj_k is not None
        assert result.series[18].boll_upper is None
        assert result.series[19].boll_upper is not None
        assert result.series[12].atr14 is None
        assert result.series[13].atr14 is not None

        latest = result.latest
        assert latest is not None
        assert latest.ma5 == round(sum(closes[-5:]) / 5, 4)
        assert latest.ma10 == round(sum(closes[-10:]) / 10, 4)
        assert latest.ma20 == round(sum(closes[-20:]) / 20, 4)
        assert latest.ma60 == round(sum(closes[-60:]) / 60, 4)
        assert latest.volume_ratio_20 == 2.5
        assert latest.atr14 is not None and latest.atr14_pct is not None
        assert latest.macd_hist == round(2.0 * (latest.macd_dif - latest.macd_dea), 4)

        codes = {s.code for s in result.signals}
        assert "ma_bullish_alignment" in codes
        assert "breakout_20d_high" in codes
        assert "volume_surge_up" in codes
        assert "rsi_overbought" in codes
    finally:
        db.close()


def test_pattern_detection_rules_cover_core_signals() -> None:
    series = [
        _pt(i, open_p=10.0, high=10.5, low=9.5, close=10.2, ma20=9.5 + i * 0.02)
        for i in range(25)
    ]
    # Add pullback + engulfing + gap + long lower shadow + MACD/KDJ golden crosses
    series[-2] = _pt(
        23,
        open_p=10.8,
        high=11.0,
        low=10.0,
        close=10.1,
        ma20=10.0,
        macd_dif=0.1,
        macd_dea=0.2,
        kdj_k=22.0,
        kdj_d=25.0,
    )
    series[-1] = _pt(
        24,
        open_p=10.0,
        high=12.0,
        low=9.9,
        close=11.2,
        ma5=10.6,
        ma10=10.4,
        ma20=10.1,
        ma60=9.5,
        macd_dif=0.25,
        macd_dea=0.21,
        kdj_k=29.0,
        kdj_d=26.0,
        boll_upper=11.0,
        boll_lower=9.2,
        boll_bw=7.5,
        vol_ratio=2.1,
        change_pct=10.89,
    )
    codes = {s.code for s in _detect_signals(series)}
    assert {
        "ma_bullish_alignment",
        "breakout_20d_high",
        "uptrend_pullback_ma20",
        "bollinger_squeeze",
        "bollinger_upper_breakout",
        "volume_surge_up",
        "macd_golden_cross",
        "kdj_oversold_golden_cross",
        "bullish_engulfing",
    }.issubset(codes)

    # Gap up + long lower shadow
    gap_series = [
        _pt(0, open_p=10.0, high=10.5, low=9.8, close=10.2),
        _pt(1, open_p=11.5, high=11.8, low=10.7, close=11.6),
    ]
    gap_codes = {s.code for s in _detect_signals(gap_series)}
    assert "gap_up" in gap_codes
    assert "long_lower_shadow" in gap_codes


def test_support_resistance_extraction_and_deduplication() -> None:
    lows = [
        10.0, 9.8, 9.0, 9.7, 9.9,  # pivot low 9.0
        10.2, 10.5, 11.2, 10.6, 10.3,  # pivot high 11.2
        10.1, 9.6, 9.05, 9.5, 10.0,  # near-duplicate pivot low ~9.05
        10.2, 10.8, 11.5, 10.9, 10.4,  # pivot high 11.5
        10.2, 10.1, 10.0, 10.1, 10.3,
    ]
    series = [
        _pt(
            i,
            open_p=v,
            high=v + 0.3,
            low=v,
            close=v + 0.1,
            ma20=9.4 if i == len(lows) - 1 else None,
        )
        for i, v in enumerate(lows)
    ]
    supports, resistances = _extract_support_resistance(series)
    assert len(supports) <= 3
    assert len(resistances) <= 3
    assert all(level.price < series[-1].close for level in supports)
    assert all(level.price > series[-1].close for level in resistances)
    assert len(_dedupe_levels(list(supports), max_items=3)) == len(supports)


def test_relative_strength_exact_date_alignment_and_conflict_exclusion(tmp_path: Path) -> None:
    db = initialize_database(_settings(tmp_path))
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    try:
        bars = _make_daily_series("300750.SZ", [100.0 + i * 0.5 for i in range(30)], asof=asof)
        ingest_daily_bars(db, bars, source="fqgate", batch_id="b1")
        # Same-timestamp conflict on one bar must be excluded.
        conflict_bar = _make_daily_series(
            "300750.SZ", [999.0], start=bars[10].trade_date, asof=asof
        )
        ingest_daily_bars(db, conflict_bar, source="fqgate", batch_id="b-conflict")

        # Index missing one date -> RS still aligns strictly on matching dates.
        idx_bars = [
            IndexBar(
                "000300.SH",
                b.trade_date,
                Decimal(f"{4000 + i * 5:.2f}"),
                Decimal(f"{4000 + i * 5 + 10:.2f}"),
                Decimal(f"{4000 + i * 5 - 10:.2f}"),
                Decimal(f"{4000 + i * 5:.2f}"),
                10000,
                Decimal("1000000"),
                asof,
            )
            for i, b in enumerate(bars)
            if i != 5
        ]
        import_index_bars(db, idx_bars, source="fqgate", batch_id="idx1")

        result = calculate_technical_analysis(
            db,
            "300750.SZ",
            bars[-1].trade_date,
            asof=datetime.now(UTC) + timedelta(minutes=1),
            benchmark_index_id="000300.SH",
        )
        assert result.data_quality == "partial_history"
        assert result.ambiguous_keys == 1
        assert "ambiguous_daily_bar_versions_excluded:1" in result.warnings
        assert "ma60_and_60d_return_require_at_least_60_bars" in result.warnings
        assert result.observed_bars == 29
        assert result.relative_strength.available is True
        assert result.relative_strength.aligned_sessions == 28
        assert result.relative_strength.rs_5d_pct is not None
        assert result.relative_strength.rs_20d_pct is not None
        assert result.relative_strength.rs_60d_pct is None
    finally:
        db.close()


def test_technical_analysis_api_and_empty_state(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))

    # Uninitialized DB returns 409
    r409 = client.get(
        "/api/v1/market-data/technical/analysis",
        params={
            "instrument_id": "600519.SH",
            "trade_date": "2026-12-25",
            "asof": "2026-12-27T15:00:00+08:00",
        },
    )
    assert r409.status_code == 409

    db = initialize_database(settings)
    db.close()

    # Naive asof returns 422
    r422 = client.get(
        "/api/v1/market-data/technical/analysis",
        params={
            "instrument_id": "600519.SH",
            "trade_date": "2026-12-25",
            "asof": "2026-12-27T15:00:00",
        },
    )
    assert r422.status_code == 422

    # Empty data returns 200 with data_quality == no_data
    r200 = client.get(
        "/api/v1/market-data/technical/analysis",
        params={
            "instrument_id": "600519.SH",
            "trade_date": "2026-12-25",
            "asof": "2026-12-27T15:00:00+08:00",
        },
    )
    assert r200.status_code == 200
    payload = r200.json()
    assert payload["data_quality"] == "no_data"
    assert payload["observed_bars"] == 0
    assert payload["latest"] is None
    assert payload["series"] == []
