"""Tests for review_engine: streaks, limit rules, mainlines, roles, coverage gate."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from agu.config import Settings
from agu.price_limits import LimitState, StreakObservation, calculate_limit_up_streaks
from agu.review_engine import (
    ReviewDataIncompleteError,
    build_daily_review,
    evaluate_entry_conditions,
    load_features,
)
from agu.storage import initialize_database

_ASOF = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


def _seed_review_db(tmp_path: Path, *, with_concepts: bool = True):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    base = date(2026, 12, 1)
    days = [base + timedelta(days=i) for i in range(12)]

    # Price limit rules: MAIN 10%, MAIN ST 5%, CHINEXT 20%
    conn.executemany(
        """
        INSERT INTO price_limit_rules (
            exchange, board, security_status, effective_from, effective_to,
            limit_pct, no_limit_first_sessions, tick_size, source, source_asof
        ) VALUES (?, ?, ?, ?, NULL, ?, 0, 0.01, 'test', ?)
        """,
        [
            ("SH", "MAIN", "NORMAL", date(2020, 1, 1), Decimal("0.10"), _ASOF),
            ("SH", "MAIN", "ST", date(2020, 1, 1), Decimal("0.05"), _ASOF),
            ("SZ", "CHINEXT", "NORMAL", date(2020, 1, 1), Decimal("0.20"), _ASOF),
        ],
    )

    instruments = [
        ("600001.SH", "600001", "SH", "龙头A", "MAIN", "NORMAL", 30.0),
        ("600002.SH", "600002", "SH", "中军B", "MAIN", "NORMAL", 300.0),
        ("600003.SH", "600003", "SH", "ST股C", "MAIN", "ST", 50.0),
        ("300001.SZ", "300001", "SZ", "创板D", "CHINEXT", "NORMAL", 80.0),
        ("600004.SH", "600004", "SH", "跟风E", "MAIN", "NORMAL", 40.0),
        ("600005.SH", "600005", "SH", "非主线F", "MAIN", "NORMAL", 60.0),
    ]
    for iid, sym, ex, name, board, status, _mv in instruments:
        conn.execute(
            """
            INSERT INTO instrument_master (
                instrument_id, symbol, exchange, name, instrument_type,
                list_date, status, source, source_asof
            ) VALUES (?, ?, ?, ?, 'STOCK', DATE '2020-01-01', 'ACTIVE', 'test', ?)
            """,
            [iid, sym, ex, name, _ASOF],
        )
        conn.execute(
            """
            INSERT INTO instrument_classifications (
                instrument_id, exchange, board, security_status, effective_from, source, source_asof
            ) VALUES (?, ?, ?, ?, DATE '2020-01-01', 'test', ?)
            """,
            [iid, ex, board, status, _ASOF],
        )

    # Generate daily bars
    prices = {iid: Decimal("10.00") for iid, *_ in instruments}
    for idx, d in enumerate(days):
        for iid, _sym, _ex, _name, _board, _status, _mv in instruments:
            prev = prices[iid]
            op = prev
            hi = prev
            lo = prev
            cl = prev
            vol = 100000
            to = Decimal("100000000")
            if iid == "600001.SH" and idx >= 9:
                # 3 consecutive 10% limit-ups (non one-word)
                cl = (prev * Decimal("1.10")).quantize(Decimal("0.01"))
                op = (prev * Decimal("1.02")).quantize(Decimal("0.01"))
                hi = cl
                lo = op
                to = Decimal("500000000")
            elif iid == "600002.SH":
                # Steady uptrend above MA5 and MA10, huge turnover
                cl = (prev * Decimal("1.02")).quantize(Decimal("0.01"))
                op = prev
                hi = cl
                lo = prev
                to = Decimal("2000000000")
            elif iid == "600003.SH" and idx == 11:
                # ST 5% limit-up
                cl = (prev * Decimal("1.05")).quantize(Decimal("0.01"))
                hi = cl
            elif iid == "300001.SZ" and idx == 11:
                # ChiNext 20% limit-up
                cl = (prev * Decimal("1.20")).quantize(Decimal("0.01"))
                hi = cl
            elif iid == "600004.SH" and idx == 11:
                # Laggard follower (+1.5% today, 0% prior 5d)
                cl = (prev * Decimal("1.015")).quantize(Decimal("0.01"))
                hi = cl
                to = Decimal("200000000")
            elif iid == "600005.SH" and idx == 11:
                # Non-mainline active (+4%)
                cl = (prev * Decimal("1.04")).quantize(Decimal("0.01"))
                hi = cl
                to = Decimal("300000000")

            conn.execute(
                """
                INSERT INTO daily_bars (
                    instrument_id, trade_date, open, high, low, close,
                    volume, turnover, source, source_asof
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'test', ?)
                """,
                [iid, d, op, hi, lo, cl, vol, to, _ASOF],
            )
            prices[iid] = cl

    # Market cap snapshots on last day
    last_d = days[-1]
    for iid, _sym, _ex, _name, _board, _status, mv in instruments:
        conn.execute(
            """
            INSERT INTO review_stock_snapshots (
                trade_date, instrument_id, float_mv, total_mv, turnover_rate, source, source_asof
            ) VALUES (?, ?, ?, ?, 5.0, 'test', ?)
            """,
            [last_d, iid, Decimal(str(mv)), Decimal(str(mv)), _ASOF],
        )

    if with_concepts:
        conn.execute(
            """
            INSERT INTO sector_master (sector_id, sector_name, sector_type, source, source_asof)
            VALUES ('EMC_AI', '人工智能', 'concept', 'test', ?),
                   ('EMC_NOISE', '融资融券', 'concept', 'test', ?)
            """,
            [_ASOF, _ASOF],
        )
        for iid in ("600001.SH", "600002.SH", "300001.SZ", "600004.SH"):
            conn.execute(
                """
                INSERT INTO sector_membership (
                    sector_id, instrument_id, effective_from, source, source_asof
                )
                VALUES ('EMC_AI', ?, DATE '2020-01-01', 'test', ?)
                """,
                [iid, _ASOF],
            )
        conn.execute(
            """
            INSERT INTO sector_membership (
                sector_id, instrument_id, effective_from, source, source_asof
            )
            VALUES ('EMC_NOISE', '600005.SH', DATE '2020-01-01', 'test', ?)
            """,
            [_ASOF],
        )
    return conn, days


def test_streak_sql_matches_python_reference(tmp_path: Path) -> None:
    conn, days = _seed_review_db(tmp_path)
    try:
        feats = [
            f for f in load_features(conn, days[0], days[-1]) if f.instrument_id == "600001.SH"
        ]
        obs = [
            StreakObservation(
                f.trade_date,
                LimitState.LIMIT_UP
                if f.limit_state == "limit_up"
                else LimitState.ONE_WORD_LIMIT_UP
                if f.limit_state == "one_word_up"
                else LimitState.UNKNOWN
                if f.limit_state == "unknown"
                else LimitState.NORMAL,
            )
            for f in feats
        ]
        ref = calculate_limit_up_streaks(obs)
        for f in feats:
            assert f.streak == ref[f.trade_date]
        assert feats[-1].streak == 3
    finally:
        conn.close()


def test_limit_rules_and_daily_review_roles(tmp_path: Path) -> None:
    conn, days = _seed_review_db(tmp_path)
    try:
        last_feats = {f.instrument_id: f for f in load_features(conn, days[-1], days[-1])}
        assert last_feats["600003.SH"].limit_state == "limit_up"  # ST 5%
        assert last_feats["300001.SZ"].limit_state == "limit_up"  # ChiNext 20%

        review = build_daily_review(conn, days[-1])
        assert all(t["sector_name"] != "融资融券" for t in review["themes"])
        assert any(t["sector_name"] == "人工智能" and t["is_mainline"] for t in review["themes"])
        assert [d["instrument_id"] for d in review["dragons"]] == ["600001.SH"]
        assert any(c["instrument_id"] == "600002.SH" for c in review["core_stocks"])
        warn_tags = {(w["instrument_id"], w["tag"]) for w in review["warnings"]}
        assert ("600004.SH", "低位跟风") in warn_tags
        assert ("600005.SH", "非主线") in warn_tags
        assert len(review["watchlist"]) >= 2
    finally:
        conn.close()


def test_coverage_and_concept_gates(tmp_path: Path) -> None:
    conn, days = _seed_review_db(tmp_path, with_concepts=False)
    try:
        with pytest.raises(ReviewDataIncompleteError, match="概念"):
            build_daily_review(conn, days[-1])
        with pytest.raises(ReviewDataIncompleteError, match="覆盖不足"):
            build_daily_review(conn, date(2026, 11, 1))
    finally:
        conn.close()


def test_evaluate_entry_conditions() -> None:
    conds = [
        {"kind": "open_pct_between", "low": 0.0, "high": 5.0, "label": "高开0-5%"},
        {"kind": "price_above", "value": 10.0, "label": "站稳昨收"},
        {"kind": "stop_below", "value": 9.5, "label": "止损"},
    ]
    _, triggered, stop_hit = evaluate_entry_conditions(
        conds, price=10.3, open_price=10.2, prev_close=10.0
    )
    assert triggered is True and stop_hit is False

    _, triggered2, stop_hit2 = evaluate_entry_conditions(
        conds, price=9.4, open_price=10.2, prev_close=10.0
    )
    assert triggered2 is False and stop_hit2 is True


def test_trading_session_fraction() -> None:
    from agu.review_engine import trading_session_fraction

    assert trading_session_fraction(datetime(2026, 12, 30, 9, 20)) is None
    assert trading_session_fraction(datetime(2026, 12, 30, 9, 40)) == 0.25
    assert trading_session_fraction(datetime(2026, 12, 30, 10, 30)) == 0.25
    assert trading_session_fraction(datetime(2026, 12, 30, 12, 0)) == 0.5
    assert trading_session_fraction(datetime(2026, 12, 30, 14, 0)) == 0.75
    assert trading_session_fraction(datetime(2026, 12, 30, 15, 5)) == 1.0


def test_classify_live_theme_dimensions() -> None:
    from agu.review_engine import classify_live_theme

    bull_trend = {
        "last_close": 110.0,
        "ma5": 108.0,
        "ma10": 105.0,
        "ma20": 100.0,
        "ret_20d": 12.0,
        "avg_turnover_5d_yi": 100.0,
        "above_ma10": True,
        "above_ma20": True,
        "ma_status": "多头趋势",
    }
    bear_trend = {
        "last_close": 90.0,
        "ma5": 92.0,
        "ma10": 95.0,
        "ma20": 100.0,
        "ret_20d": -10.0,
        "avg_turnover_5d_yi": 100.0,
        "above_ma10": False,
        "above_ma20": False,
        "ma_status": "MA20下方",
    }
    breakout_trend = {
        "last_close": 99.0,
        "ma5": 97.0,
        "ma10": 98.0,
        "ma20": 100.0,
        "ret_20d": 1.0,
        "avg_turnover_5d_yi": 100.0,
        "above_ma10": True,
        "above_ma20": False,
        "ma_status": "MA20下方",
    }

    # 主线延续
    r1 = classify_live_theme(
        {"live_rank": 1, "pct_change": 3.0, "turnover_yi": 60.0, "leader_pct": 10.0},
        prior_top5_days=3,
        was_mainline=True,
        trend=bull_trend,
        session_fraction=0.5,
    )
    assert r1["verdict"] == "主线延续"

    # 趋势加速 (not in top5 prior 5d, but bull trend above MA10/MA20 + vol_ratio >= 1.1)
    r2 = classify_live_theme(
        {"live_rank": 2, "pct_change": 2.5, "turnover_yi": 60.0, "leader_pct": 8.0},
        prior_top5_days=0,
        was_mainline=False,
        trend=bull_trend,
        session_fraction=0.5,
    )
    assert r2["verdict"] == "趋势加速"
    assert r2["vol_ratio"] == 1.2

    # 新题材首启 (breakout above MA20 + vol_ratio >= 1.5 + strong leader >= 7%)
    r3 = classify_live_theme(
        {"live_rank": 3, "pct_change": 2.0, "turnover_yi": 85.0, "leader_pct": 10.0},
        prior_top5_days=0,
        was_mainline=False,
        trend=breakout_trend,
        session_fraction=0.5,
    )
    assert r3["verdict"] == "新题材首启"
    assert r3["ma_status"] == "突破MA20"

    # 高概率一日游 (bearish below MA20 + low volume)
    r4 = classify_live_theme(
        {"live_rank": 4, "pct_change": 1.8, "turnover_yi": 40.0, "leader_pct": 4.0},
        prior_top5_days=0,
        was_mainline=False,
        trend=bear_trend,
        session_fraction=0.5,
    )
    assert "一日游" in r4["verdict"]


def test_compute_concept_trend_stats(tmp_path: Path) -> None:
    from agu.review_engine import compute_concept_trend_stats

    conn, days = _seed_review_db(tmp_path)
    try:
        stats = compute_concept_trend_stats(conn, days[-1])
        assert "人工智能" in stats
        assert "融资融券" not in stats
        assert stats["人工智能"]["above_ma20"] is True
        assert stats["人工智能"]["avg_turnover_5d_yi"] > 0
    finally:
        conn.close()
