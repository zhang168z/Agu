"""Deterministic event-driven backtest runner over an explicit order schedule.

The engine consumes precomputed orders and daily execution bars. It does not
generate trading signals or claim that daily OHLCV proves opening-auction fills.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    ExecutionResult,
    ExecutionStatus,
    OrderRequest,
    PortfolioLedger,
)


@dataclass(frozen=True, slots=True)
class BacktestOrder:
    signal_date: date
    order: OrderRequest

    @property
    def execution_date(self) -> date:
        return self.order.trade_date


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    initial_cash: Decimal
    execution_costs: ExecutionCostConfig

    def __post_init__(self) -> None:
        if self.initial_cash <= 0:
            raise ValueError("initial_cash must be positive")


@dataclass(frozen=True, slots=True)
class BacktestTrade:
    signal_date: date
    execution_date: date
    result: ExecutionResult


@dataclass(frozen=True, slots=True)
class DailyEquitySnapshot:
    trade_date: date
    cash: Decimal
    market_value: Decimal | None
    equity: Decimal | None
    stale_position_count: int
    unpriced_position_count: int


@dataclass(frozen=True, slots=True)
class BacktestMetrics:
    order_count: int
    filled_order_count: int
    unfilled_order_count: int
    rejected_order_count: int
    fill_rate_pct: Decimal | None
    total_fees: Decimal
    final_equity: Decimal | None
    total_return_pct: Decimal | None
    max_drawdown_pct: Decimal | None
    stale_position_days: int
    unpriced_position_days: int


@dataclass(frozen=True, slots=True)
class BacktestResult:
    trades: tuple[BacktestTrade, ...]
    equity_curve: tuple[DailyEquitySnapshot, ...]
    metrics: BacktestMetrics
    assumptions: tuple[str, ...]


def _max_drawdown_pct(
    snapshots: Sequence[DailyEquitySnapshot],
) -> Decimal | None:
    if any(snapshot.equity is None for snapshot in snapshots):
        return None
    peak: Decimal | None = None
    max_drawdown = Decimal("0")
    observations = 0
    for snapshot in snapshots:
        if snapshot.equity is None or snapshot.equity <= 0:
            continue
        observations += 1
        peak = snapshot.equity if peak is None else max(peak, snapshot.equity)
        drawdown = (snapshot.equity / peak - Decimal("1")) * Decimal("100")
        max_drawdown = max(max_drawdown, -drawdown)
    return max_drawdown if observations else None


def run_backtest(
    orders: Sequence[BacktestOrder],
    *,
    sessions: Sequence[date],
    bars_by_date: Mapping[date, Mapping[str, DailyExecutionBar]],
    config: BacktestConfig,
    input_limitations: Sequence[str] = (),
) -> BacktestResult:
    """Run next-session open orders with T+1, costs, conservative fills, and daily NAV.

    Every order must be signalled on an open session and execute on the next
    open session. Missing marks carry forward the last traded close and are
    counted as stale; positions without any known close make that day's NAV
    unavailable rather than being valued at zero.
    """
    ordered_sessions = tuple(sessions)
    if not ordered_sessions:
        raise ValueError("sessions cannot be empty")
    if tuple(sorted(set(ordered_sessions))) != ordered_sessions:
        raise ValueError("sessions must be unique and strictly increasing")
    next_session = {
        ordered_sessions[index]: ordered_sessions[index + 1]
        for index in range(len(ordered_sessions) - 1)
    }

    for trade_date, day_bars in bars_by_date.items():
        for instrument_id, bar in day_bars.items():
            if bar.trade_date != trade_date or bar.instrument_id != instrument_id:
                raise ValueError("bars_by_date key does not match bar identity")

    orders_by_date: dict[date, list[BacktestOrder]] = {}
    for item in orders:
        if item.signal_date not in next_session:
            raise ValueError("signal_date must have a following open session")
        if next_session[item.signal_date] != item.execution_date:
            raise ValueError("orders must execute on the next open session")
        orders_by_date.setdefault(item.execution_date, []).append(item)

    ledger = PortfolioLedger(cash=config.initial_cash)
    last_close: dict[str, Decimal] = {}
    trades: list[BacktestTrade] = []
    equity_curve: list[DailyEquitySnapshot] = []

    for trade_date in ordered_sessions:
        day_bars = bars_by_date.get(trade_date, {})
        for item in orders_by_date.get(trade_date, []):
            bar = day_bars.get(item.order.instrument_id)
            result = ledger.apply_order(
                item.order,
                bar,
                config.execution_costs,
            )
            trades.append(
                BacktestTrade(
                    signal_date=item.signal_date,
                    execution_date=trade_date,
                    result=result,
                )
            )

        quantities: dict[str, int] = {}
        for lot in ledger.lots:
            quantities[lot.instrument_id] = (
                quantities.get(lot.instrument_id, 0) + lot.quantity
            )

        market_value = Decimal("0")
        stale_count = 0
        unpriced_count = 0
        for instrument_id, quantity in quantities.items():
            bar = day_bars.get(instrument_id)
            if bar is not None and not bar.suspended and bar.volume > 0:
                last_close[instrument_id] = bar.close
            elif instrument_id in last_close:
                stale_count += 1
            else:
                unpriced_count += 1
                continue
            market_value += last_close[instrument_id] * quantity

        known_market_value = None if unpriced_count else market_value
        equity = (
            None if known_market_value is None else ledger.cash + known_market_value
        )
        equity_curve.append(
            DailyEquitySnapshot(
                trade_date=trade_date,
                cash=ledger.cash,
                market_value=known_market_value,
                equity=equity,
                stale_position_count=stale_count,
                unpriced_position_count=unpriced_count,
            )
        )

    filled = sum(
        trade.result.status == ExecutionStatus.FILLED for trade in trades
    )
    unfilled = sum(
        trade.result.status == ExecutionStatus.UNFILLED for trade in trades
    )
    rejected = sum(
        trade.result.status == ExecutionStatus.REJECTED for trade in trades
    )
    total_fees = sum(
        (trade.result.total_fees for trade in trades),
        start=Decimal("0"),
    )
    final_equity = equity_curve[-1].equity
    total_return = (
        None
        if final_equity is None
        else (final_equity / config.initial_cash - Decimal("1")) * Decimal("100")
    )
    metrics = BacktestMetrics(
        order_count=len(trades),
        filled_order_count=filled,
        unfilled_order_count=unfilled,
        rejected_order_count=rejected,
        fill_rate_pct=(
            Decimal(filled) / Decimal(len(trades)) * Decimal("100")
            if trades
            else None
        ),
        total_fees=total_fees,
        final_equity=final_equity,
        total_return_pct=total_return,
        max_drawdown_pct=_max_drawdown_pct(equity_curve),
        stale_position_days=sum(
            snapshot.stale_position_count for snapshot in equity_curve
        ),
        unpriced_position_days=sum(
            snapshot.unpriced_position_count for snapshot in equity_curve
        ),
    )
    return BacktestResult(
        trades=tuple(trades),
        equity_curve=tuple(equity_curve),
        metrics=metrics,
        assumptions=(
            "Orders are supplied by a strategy and execute at the next open session.",
            (
                "Signal generation and provider source/ingestion provenance are not "
                "validated by this engine; callers must supply point-in-time orders "
                "and execution inputs."
            ),
            (
                "Opening fills use configured slippage and daily OHLCV assumptions; "
                "queue priority and partial fills are not modelled."
            ),
            (
                "One-word limit sessions, open-at-limit orders, suspensions, missing "
                "bars, and unknown limit rules are not assumed filled."
            ),
            "T+1 is enforced from acquisition-date position lots.",
            "Missing daily marks carry forward the last traded close and are counted as stale.",
            "Positions without any known close make that day's NAV unavailable.",
            (
                "Corporate actions, dividends, financing costs, and taxes not included "
                "in ExecutionCostConfig are not modelled."
            ),
            *input_limitations,
        ),
    )
