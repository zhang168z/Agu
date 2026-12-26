from datetime import date
from decimal import Decimal

from agu.backtest import DailyEquitySnapshot
from agu.benchmark import compare_to_benchmark


def snapshot(day, equity, *, stale=0, unpriced=0):
    return DailyEquitySnapshot(
        trade_date=day,
        cash=Decimal("0"),
        market_value=Decimal(equity),
        equity=Decimal(equity),
        stale_position_count=stale,
        unpriced_position_count=unpriced,
    )


def test_benchmark_comparison_reports_excess_beta_and_tracking_error():
    days = [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)]
    curve = [snapshot(days[0], "100"), snapshot(days[1], "110"), snapshot(days[2], "105")]
    closes = {
        days[0]: Decimal("100"),
        days[1]: Decimal("105"),
        days[2]: Decimal("111.3"),
    }

    result = compare_to_benchmark(curve, closes, index_id="000300.SH")

    assert result.available is True
    assert result.observation_count == 2
    assert result.benchmark_total_return_pct == Decimal("11.3000")
    assert result.excess_return_pct == Decimal("-6.3000")
    assert result.beta is not None
    assert result.beta < 0
    assert result.tracking_error_pct is not None
    assert result.tracking_error_pct > 0
    assert result.information_ratio is not None


def test_benchmark_comparison_withholds_results_when_index_session_is_missing():
    days = [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)]
    curve = [snapshot(day, "100") for day in days]
    closes = {days[0]: Decimal("100"), days[2]: Decimal("101")}

    result = compare_to_benchmark(curve, closes, index_id="000300.SH")

    assert result.available is False
    assert result.observation_count == 0
    assert result.beta is None
    assert "missing" in result.unavailable_reason


def test_benchmark_comparison_rejects_stale_strategy_marks():
    days = [date(2026, 12, 18), date(2026, 12, 21)]
    curve = [snapshot(days[0], "100"), snapshot(days[1], "101", stale=1)]
    closes = {days[0]: Decimal("100"), days[1]: Decimal("102")}

    result = compare_to_benchmark(curve, closes, index_id="000300.SH")

    assert result.available is False
    assert "stale" in result.unavailable_reason


def test_benchmark_comparison_uses_only_oos_period_and_pretest_baseline():
    days = [
        date(2026, 12, 17),
        date(2026, 12, 18),
        date(2026, 12, 21),
        date(2026, 12, 22),
    ]
    curve = [
        snapshot(days[0], "100"),
        snapshot(days[1], "500"),
        snapshot(days[2], "525"),
        snapshot(days[3], "551.25"),
    ]
    closes = {
        days[0]: Decimal("100"),
        days[1]: Decimal("200"),
        days[2]: Decimal("210"),
        days[3]: Decimal("220.5"),
    }

    result = compare_to_benchmark(
        curve,
        closes,
        index_id="000300.SH",
        metrics_start_date=days[1],
    )

    assert result.available is True
    assert result.observation_count == 3
    assert result.benchmark_total_return_pct == Decimal("120.500")
    assert result.excess_return_pct == Decimal("330.7500")


def test_benchmark_comparison_uses_initial_cash_and_prior_index_close():
    days = [date(2026, 12, 18), date(2026, 12, 21)]
    curve = [snapshot(days[0], "110"), snapshot(days[1], "121")]
    closes = {
        date(2026, 12, 17): Decimal("200"),
        days[0]: Decimal("210"),
        days[1]: Decimal("220.5"),
    }

    result = compare_to_benchmark(
        curve,
        closes,
        index_id="000300.SH",
        initial_equity=Decimal("100"),
    )

    assert result.available is True
    assert result.observation_count == 2
    assert result.benchmark_total_return_pct == Decimal("10.2500")
    assert result.excess_return_pct == Decimal("10.7500")
