"""Deterministic checks for review_strategies on top of run_backtest."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from agu.config import Settings
from agu.review_strategies import run_strategy_comparison
from agu.storage import initialize_database

_ASOF = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


def test_strategy_comparison_one_word_unfilled_and_t_plus_1(tmp_path: Path) -> None:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    try:
        conn.execute(
            """
            INSERT INTO price_limit_rules (
                exchange, board, security_status, effective_from, effective_to,
                limit_pct, no_limit_first_sessions, tick_size, source, source_asof
            ) VALUES ('SH', 'MAIN', 'NORMAL', DATE '2020-01-01', NULL, 0.10, 0, 0.01, 'test', ?)
            """,
            [_ASOF],
        )
        conn.execute(
            """
            INSERT INTO instrument_master (
                instrument_id, symbol, exchange, name, instrument_type,
                list_date, status, source, source_asof
            ) VALUES (
                '600001.SH', '600001', 'SH', '龙头A', 'STOCK',
                DATE '2020-01-01', 'ACTIVE', 'test', ?
            )
            """,
            [_ASOF],
        )
        conn.execute(
            """
            INSERT INTO instrument_classifications (
                instrument_id, exchange, board, security_status, effective_from, source, source_asof
            ) VALUES ('600001.SH', 'SH', 'MAIN', 'NORMAL', DATE '2020-01-01', 'test', ?)
            """,
            [_ASOF],
        )
        conn.execute(
            """
            INSERT INTO sector_master (sector_id, sector_name, sector_type, source, source_asof)
            VALUES ('EMC_TEST', '测试主线', 'concept', 'test', ?)
            """,
            [_ASOF],
        )
        conn.execute(
            """
            INSERT INTO sector_membership (
                sector_id, instrument_id, effective_from, source, source_asof
            )
            VALUES ('EMC_TEST', '600001.SH', DATE '2020-01-01', 'test', ?)
            """,
            [_ASOF],
        )

        # 8 days: day 2 & 3 are turnover 10% limit-ups (triggers B on day 3),
        # day 4 is one-word limit-up (buy MUST stay unfilled!).
        base = date(2026, 12, 1)
        days = [base + timedelta(days=i) for i in range(8)]
        prev = Decimal("10.00")
        for idx, d in enumerate(days):
            if idx in (2, 3):
                cl = (prev * Decimal("1.10")).quantize(Decimal("0.01"))
                op = (prev * Decimal("1.02")).quantize(Decimal("0.01"))
                hi, lo = cl, op
            elif idx == 4:
                cl = (prev * Decimal("1.10")).quantize(Decimal("0.01"))
                op = hi = lo = cl  # one-word limit-up
            else:
                op = hi = lo = cl = prev
            conn.execute(
                """
                INSERT INTO daily_bars (
                    instrument_id, trade_date, open, high, low, close,
                    volume, turnover, source, source_asof
                ) VALUES ('600001.SH', ?, ?, ?, ?, ?, 100000, 500000000, 'test', ?)
                """,
                [d, op, hi, lo, cl, _ASOF],
            )
            prev = cl

        res = run_strategy_comparison(
            conn, days[0], days[-1], strategies=["A", "B", "C"], initial_cash=Decimal("100000")
        )
        assert [r["id"] for r in res["results"]] == ["A", "B", "C"]
        assert res["warnings"]
        strat_b = next(r for r in res["results"] if r["id"] == "B")
        buy_on_one_word = [
            t
            for t in strat_b["trades"]
            if t["execution_date"] == days[4].isoformat() and t["side"] == "buy"
        ]
        assert buy_on_one_word and buy_on_one_word[0]["status"] == "unfilled"
    finally:
        conn.close()
