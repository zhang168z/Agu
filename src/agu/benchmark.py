"""Benchmark-relative performance calculations for backtests."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from agu.backtest import DailyEquitySnapshot


@dataclass(frozen=True, slots=True)
class BenchmarkComparison:
    index_id: str
    observation_count: int
    benchmark_total_return_pct: Decimal | None
    benchmark_annualized_return_pct: Decimal | None
    excess_return_pct: Decimal | None
    beta: Decimal | None
    tracking_error_pct: Decimal | None
    information_ratio: Decimal | None
    available: bool
    unavailable_reason: str | None


def compare_to_benchmark(
    equity_curve: Sequence[DailyEquitySnapshot],
    benchmark_closes: Mapping[date, Decimal],
    *,
    index_id: str,
    metrics_start_date: date | None = None,
    initial_equity: Decimal | None = None,
) -> BenchmarkComparison:
    """Compare strategy and index close-to-close returns on identical sessions."""
    snapshots = list(equity_curve)
    if metrics_start_date is None and initial_equity is not None:
        if initial_equity <= 0 or not snapshots:
            return BenchmarkComparison(
                index_id=index_id,
                observation_count=0,
                benchmark_total_return_pct=None,
                benchmark_annualized_return_pct=None,
                excess_return_pct=None,
                beta=None,
                tracking_error_pct=None,
                information_ratio=None,
                available=False,
                unavailable_reason="A positive initial equity baseline is required.",
            )
        prior_dates = [
            item_date for item_date in benchmark_closes
            if item_date < snapshots[0].trade_date
        ]
        if not prior_dates:
            return BenchmarkComparison(
                index_id=index_id,
                observation_count=0,
                benchmark_total_return_pct=None,
                benchmark_annualized_return_pct=None,
                excess_return_pct=None,
                beta=None,
                tracking_error_pct=None,
                information_ratio=None,
                available=False,
                unavailable_reason=(
                    "A prior benchmark close for the initial-capital baseline is missing."
                ),
            )
        baseline_date = max(prior_dates)
        snapshots.insert(
            0,
            DailyEquitySnapshot(
                trade_date=baseline_date,
                cash=initial_equity,
                market_value=Decimal("0"),
                equity=initial_equity,
                stale_position_count=0,
                unpriced_position_count=0,
            ),
        )
    if metrics_start_date is not None:
        start = next(
            (i for i, item in enumerate(snapshots) if item.trade_date == metrics_start_date),
            None,
        )
        if start is None or start == 0:
            raise ValueError("metrics_start_date requires a preceding equity baseline")
        snapshots = snapshots[start - 1 :]

    def unavailable(reason: str, count: int = 0) -> BenchmarkComparison:
        return BenchmarkComparison(
            index_id=index_id,
            observation_count=count,
            benchmark_total_return_pct=None,
            benchmark_annualized_return_pct=None,
            excess_return_pct=None,
            beta=None,
            tracking_error_pct=None,
            information_ratio=None,
            available=False,
            unavailable_reason=reason,
        )

    if len(snapshots) < 2:
        return unavailable("At least two measured equity sessions are required.")
    if any(
        item.equity is None
        or item.equity <= 0
        or item.stale_position_count
        or item.unpriced_position_count
        for item in snapshots
    ):
        return unavailable("Strategy NAV contains missing, stale, or unpriced marks.")
    if any(
        item.trade_date not in benchmark_closes
        or benchmark_closes[item.trade_date] <= 0
        for item in snapshots
    ):
        return unavailable("Benchmark history is missing one or more measured sessions.")

    strategy_equities = [item.equity for item in snapshots]
    index_values = [benchmark_closes[item.trade_date] for item in snapshots]
    strategy_returns = [
        current / previous - Decimal("1")
        for previous, current in zip(
            strategy_equities[:-1], strategy_equities[1:], strict=True
        )
        if previous is not None and current is not None
    ]
    benchmark_returns = [
        current / previous - Decimal("1")
        for previous, current in zip(index_values[:-1], index_values[1:], strict=True)
    ]
    periods = len(strategy_returns)
    benchmark_total = (index_values[-1] / index_values[0] - Decimal("1")) * 100
    strategy_total = (
        strategy_equities[-1] / strategy_equities[0] - Decimal("1")
    ) * 100
    annualization = Decimal("252")
    benchmark_annualized = (
        ((index_values[-1] / index_values[0]).ln() * annualization / periods).exp()
        - Decimal("1")
    ) * 100
    mean_strategy = sum(strategy_returns, start=Decimal("0")) / periods
    mean_benchmark = sum(benchmark_returns, start=Decimal("0")) / periods
    active_returns = [
        strategy - benchmark
        for strategy, benchmark in zip(
            strategy_returns, benchmark_returns, strict=True
        )
    ]
    mean_active = sum(active_returns, start=Decimal("0")) / periods
    benchmark_variance = sum(
        ((value - mean_benchmark) ** 2 for value in benchmark_returns),
        start=Decimal("0"),
    ) / max(periods - 1, 1)
    covariance = sum(
        (
            (strategy - mean_strategy) * (benchmark - mean_benchmark)
            for strategy, benchmark in zip(
                strategy_returns, benchmark_returns, strict=True
            )
        ),
        start=Decimal("0"),
    ) / max(periods - 1, 1)
    active_variance = sum(
        ((value - mean_active) ** 2 for value in active_returns),
        start=Decimal("0"),
    ) / max(periods - 1, 1)
    tracking_error = active_variance.sqrt() * annualization.sqrt() * 100
    information_ratio = (
        mean_active / active_variance.sqrt() * annualization.sqrt()
        if active_variance > 0
        else None
    )
    beta = covariance / benchmark_variance if benchmark_variance > 0 else None
    return BenchmarkComparison(
        index_id=index_id,
        observation_count=periods,
        benchmark_total_return_pct=benchmark_total,
        benchmark_annualized_return_pct=benchmark_annualized,
        excess_return_pct=strategy_total - benchmark_total,
        beta=beta,
        tracking_error_pct=tracking_error,
        information_ratio=information_ratio,
        available=True,
        unavailable_reason=None,
    )
