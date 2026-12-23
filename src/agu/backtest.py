"""Deterministic A-share backtest runner with next-session strategy callbacks.

The engine executes orders at the next open session. Optional close callbacks
allow strategies to inspect the completed session and create orders for the
following session without same-close execution or look-ahead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    ExecutionResult,
    ExecutionStatus,
    OrderRequest,
    OrderSide,
    PortfolioLedger,
    PositionLot,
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
    signal_reason: str | None = None


@dataclass(frozen=True, slots=True)
class BacktestSessionState:
    """Read-only strategy view after a session has closed and NAV is marked."""

    trade_date: date
    next_session: date
    cash: Decimal
    positions: tuple[PositionLot, ...]
    marks: Mapping[str, Decimal]
    bars: Mapping[str, DailyExecutionBar]
    session_trades: tuple[BacktestTrade, ...]


SessionCloseCallback = Callable[
    [BacktestSessionState], Sequence[OrderRequest]
]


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
    annualized_return_pct: Decimal | None
    annualized_volatility_pct: Decimal | None
    sharpe_ratio: Decimal | None
    calmar_ratio: Decimal | None
    stale_position_days: int
    unpriced_position_days: int


@dataclass(frozen=True, slots=True)
class BacktestExitAttribution:
    signal_reason: str | None
    sell_order_count: int
    filled_exit_count: int
    unfilled_exit_count: int
    rejected_exit_count: int
    profitable_exit_count: int
    losing_exit_count: int
    total_realized_pnl: Decimal
    total_exit_fees: Decimal
    win_rate_pct: Decimal | None
    average_realized_pnl: Decimal | None


@dataclass(frozen=True, slots=True)
class BacktestResult:
    trades: tuple[BacktestTrade, ...]
    equity_curve: tuple[DailyEquitySnapshot, ...]
    metrics: BacktestMetrics
    assumptions: tuple[str, ...]
    exit_attribution: tuple[BacktestExitAttribution, ...]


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


def _risk_adjusted_metrics(
    snapshots: Sequence[DailyEquitySnapshot],
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    """Return annualized return, volatility, Sharpe, and Calmar when NAV is reliable."""
    if len(snapshots) < 2 or any(
        snapshot.equity is None
        or snapshot.equity <= 0
        or snapshot.stale_position_count
        or snapshot.unpriced_position_count
        for snapshot in snapshots
    ):
        return None, None, None, None

    equities = [snapshot.equity for snapshot in snapshots]
    returns = [
        current / previous - Decimal("1")
        for previous, current in zip(equities[:-1], equities[1:], strict=True)
        if previous is not None and current is not None
    ]
    periods = len(returns)
    if not periods:
        return None, None, None, None

    annualization_factor = Decimal("252")
    ratio = equities[-1] / equities[0]
    annualized_return_pct = (
        ((ratio.ln() * annualization_factor / Decimal(periods)).exp() - Decimal("1"))
        * Decimal("100")
    )
    annualized_volatility_pct: Decimal | None = None
    sharpe_ratio: Decimal | None = None
    if periods >= 2:
        mean_return = sum(returns, start=Decimal("0")) / Decimal(periods)
        variance = sum(
            ((value - mean_return) ** 2 for value in returns),
            start=Decimal("0"),
        ) / Decimal(periods - 1)
        daily_volatility = variance.sqrt()
        if daily_volatility > 0:
            annualized_volatility_pct = (
                daily_volatility * annualization_factor.sqrt() * Decimal("100")
            )
            sharpe_ratio = (
                mean_return / daily_volatility * annualization_factor.sqrt()
            )

    drawdown = _max_drawdown_pct(snapshots)
    calmar_ratio = (
        annualized_return_pct / drawdown
        if drawdown is not None and drawdown > 0
        else None
    )
    return (
        annualized_return_pct,
        annualized_volatility_pct,
        sharpe_ratio,
        calmar_ratio,
    )


def run_backtest(
    orders: Sequence[BacktestOrder],
    *,
    sessions: Sequence[date],
    bars_by_date: Mapping[date, Mapping[str, DailyExecutionBar]],
    config: BacktestConfig,
    input_limitations: Sequence[str] = (),
    on_session_close: SessionCloseCallback | None = None,
    metrics_start_date: date | None = None,
) -> BacktestResult:
    """Run next-session open orders with T+1, costs, and daily NAV.

    Static orders and callback-generated orders must execute on the next open
    session. The callback runs after that session's close mark and receives a
    snapshot of cash, lots, marks, bars, and fills from that session. It may
    only create orders for the following session. It is not called on the final
    session because no later execution session exists.

    Missing marks carry forward the last traded close and are counted as stale;
    positions without any known close make that day's NAV unavailable.
    """
    ordered_sessions = tuple(sessions)
    if not ordered_sessions:
        raise ValueError("sessions cannot be empty")
    if tuple(sorted(set(ordered_sessions))) != ordered_sessions:
        raise ValueError("sessions must be unique and strictly increasing")
    metrics_start_index = 0
    if metrics_start_date is not None:
        if metrics_start_date not in ordered_sessions:
            raise ValueError("metrics_start_date must be one of the backtest sessions")
        metrics_start_index = ordered_sessions.index(metrics_start_date)
        if metrics_start_index == 0:
            raise ValueError("metrics_start_date requires a preceding baseline session")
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
        session_trade_start = len(trades)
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
                    signal_reason=item.order.signal_reason,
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

        if on_session_close is not None and trade_date in next_session:
            state = BacktestSessionState(
                trade_date=trade_date,
                next_session=next_session[trade_date],
                cash=ledger.cash,
                positions=tuple(ledger.lots),
                marks=dict(last_close),
                bars=dict(day_bars),
                session_trades=tuple(trades[session_trade_start:]),
            )
            generated = tuple(on_session_close(state))
            existing_keys = {
                (item.order.instrument_id, item.order.side)
                for item in orders_by_date.get(state.next_session, [])
            }
            for order in generated:
                if order.trade_date != state.next_session:
                    raise ValueError(
                        "session-close callback orders must target the next open session"
                    )
                key = (order.instrument_id, order.side)
                if key in existing_keys:
                    raise ValueError(
                        "duplicate instrument-side order for the next open session"
                    )
                existing_keys.add(key)
                orders_by_date.setdefault(state.next_session, []).append(
                    BacktestOrder(signal_date=trade_date, order=order)
                )

    metric_trades = (
        trades
        if metrics_start_date is None
        else [trade for trade in trades if trade.execution_date >= metrics_start_date]
    )
    metric_snapshots = (
        equity_curve
        if metrics_start_date is None
        else [equity_curve[metrics_start_index - 1], *equity_curve[metrics_start_index:]]
    )
    filled = sum(
        trade.result.status == ExecutionStatus.FILLED for trade in metric_trades
    )
    unfilled = sum(
        trade.result.status == ExecutionStatus.UNFILLED for trade in metric_trades
    )
    rejected = sum(
        trade.result.status == ExecutionStatus.REJECTED for trade in metric_trades
    )
    total_fees = sum(
        (trade.result.total_fees for trade in metric_trades),
        start=Decimal("0"),
    )
    final_equity = equity_curve[-1].equity
    baseline_equity = (
        config.initial_cash
        if metrics_start_date is None
        else equity_curve[metrics_start_index - 1].equity
    )
    total_return = (
        None
        if final_equity is None or baseline_equity is None or baseline_equity <= 0
        else (final_equity / baseline_equity - Decimal("1")) * Decimal("100")
    )
    (
        annualized_return_pct,
        annualized_volatility_pct,
        sharpe_ratio,
        calmar_ratio,
    ) = _risk_adjusted_metrics(metric_snapshots)
    max_drawdown_pct = _max_drawdown_pct(metric_snapshots)
    metrics = BacktestMetrics(
        order_count=len(metric_trades),
        filled_order_count=filled,
        unfilled_order_count=unfilled,
        rejected_order_count=rejected,
        fill_rate_pct=(
            Decimal(filled) / Decimal(len(metric_trades)) * Decimal("100")
            if metric_trades
            else None
        ),
        total_fees=total_fees,
        final_equity=final_equity,
        total_return_pct=total_return,
        max_drawdown_pct=max_drawdown_pct,
        annualized_return_pct=annualized_return_pct,
        annualized_volatility_pct=annualized_volatility_pct,
        sharpe_ratio=sharpe_ratio,
        calmar_ratio=calmar_ratio,
        stale_position_days=sum(
            snapshot.stale_position_count for snapshot in metric_snapshots[1:]
        ),
        unpriced_position_days=sum(
            snapshot.unpriced_position_count for snapshot in metric_snapshots[1:]
        ),
    )
    exit_groups: dict[str | None, list[BacktestTrade]] = {}
    for trade in metric_trades:
        if trade.result.side == OrderSide.SELL:
            exit_groups.setdefault(trade.signal_reason, []).append(trade)
    exit_attribution: list[BacktestExitAttribution] = []
    for signal_reason, group in sorted(
        exit_groups.items(),
        key=lambda item: (item[0] is not None, item[0] or ""),
    ):
        filled_exits = [
            trade
            for trade in group
            if trade.result.status == ExecutionStatus.FILLED
            and trade.result.realized_pnl is not None
        ]
        profitable = sum(
            trade.result.realized_pnl > 0
            for trade in filled_exits
            if trade.result.realized_pnl is not None
        )
        losing = sum(
            trade.result.realized_pnl < 0
            for trade in filled_exits
            if trade.result.realized_pnl is not None
        )
        realized_pnl = sum(
            (
                trade.result.realized_pnl
                for trade in filled_exits
                if trade.result.realized_pnl is not None
            ),
            start=Decimal("0"),
        )
        exit_attribution.append(
            BacktestExitAttribution(
                signal_reason=signal_reason,
                sell_order_count=len(group),
                filled_exit_count=len(filled_exits),
                unfilled_exit_count=sum(
                    trade.result.status == ExecutionStatus.UNFILLED for trade in group
                ),
                rejected_exit_count=sum(
                    trade.result.status == ExecutionStatus.REJECTED for trade in group
                ),
                profitable_exit_count=profitable,
                losing_exit_count=losing,
                total_realized_pnl=realized_pnl,
                total_exit_fees=sum(
                    (trade.result.total_fees for trade in group),
                    start=Decimal("0"),
                ),
                win_rate_pct=(
                    Decimal(profitable) / Decimal(len(filled_exits)) * Decimal("100")
                    if filled_exits
                    else None
                ),
                average_realized_pnl=(
                    realized_pnl / Decimal(len(filled_exits))
                    if filled_exits
                    else None
                ),
            )
        )

    assumptions = [
        (
            "Orders execute at the next open session; callbacks cannot trade "
            "at the same close."
        ),
        (
            "Signal generation and provider source/ingestion provenance are not "
            "validated by this engine; callers must supply point-in-time inputs."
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
    ]
    assumptions.append(
        "Annualized risk metrics use 252 trading sessions and a zero risk-free rate; "
        "they are withheld when NAV is stale or unavailable."
    )
    if metrics_start_date is not None:
        assumptions.append(
            "Performance metrics are measured only from the requested out-of-sample "
            "start date; the immediately preceding close is the equity baseline."
        )
    if on_session_close is not None:
        assumptions.append(
            "The strategy callback sees completed session data and may schedule "
            "only next-session orders."
        )
    return BacktestResult(
        trades=tuple(trades),
        equity_curve=tuple(equity_curve),
        metrics=metrics,
        assumptions=(*assumptions, *input_limitations),
        exit_attribution=tuple(exit_attribution),
    )
