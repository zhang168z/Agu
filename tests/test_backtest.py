from datetime import date
from decimal import Decimal

import pytest

from agu.backtest import (
    BacktestConfig,
    BacktestOrder,
    run_backtest,
)
from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    ExecutionStatus,
    OrderRequest,
    OrderSide,
)
from agu.price_limits import LimitState


def config():
    return BacktestConfig(
        initial_cash=Decimal("10000"),
        execution_costs=ExecutionCostConfig(
            commission_rate=Decimal("0.0003"),
            minimum_commission=Decimal("5"),
            stamp_tax_rate=Decimal("0.0005"),
            transfer_fee_rate=Decimal("0.00001"),
            slippage_bps=Decimal("10"),
        ),
    )


def bar(
    trade_date,
    *,
    open_price,
    high,
    low,
    close,
):
    return DailyExecutionBar(
        instrument_id="600000.SH",
        trade_date=trade_date,
        open_price=Decimal(open_price),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=100_000,
        tick_size=Decimal("0.01"),
        limit_state=LimitState.NORMAL,
        upper_limit=Decimal("12"),
        lower_limit=Decimal("8"),
    )


def test_event_driven_backtest_applies_next_session_orders_and_t1():
    signal_day = date(2026, 12, 18)
    buy_day = date(2026, 12, 21)
    sell_day = date(2026, 12, 22)
    orders = [
        BacktestOrder(
            signal_day,
            OrderRequest("600000.SH", buy_day, OrderSide.BUY, 100),
        ),
        BacktestOrder(
            buy_day,
            OrderRequest(
                "600000.SH",
                sell_day,
                OrderSide.SELL,
                100,
                signal_reason="stop_loss",
            ),
        ),
    ]
    result = run_backtest(
        orders,
        sessions=[signal_day, buy_day, sell_day],
        bars_by_date={
            buy_day: {
                "600000.SH": bar(
                    buy_day,
                    open_price="10",
                    high="10.80",
                    low="9.80",
                    close="10.50",
                )
            },
            sell_day: {
                "600000.SH": bar(
                    sell_day,
                    open_price="11",
                    high="11.20",
                    low="10.80",
                    close="11.00",
                )
            },
        },
        config=config(),
    )

    assert [trade.result.status for trade in result.trades] == [
        ExecutionStatus.FILLED,
        ExecutionStatus.FILLED,
    ]
    assert [snapshot.trade_date for snapshot in result.equity_curve] == [
        signal_day,
        buy_day,
        sell_day,
    ]
    assert result.equity_curve[0].equity == Decimal("10000")
    assert result.equity_curve[1].market_value == Decimal("1050.00")
    assert result.metrics.order_count == 2
    assert result.metrics.filled_order_count == 2
    assert result.metrics.fill_rate_pct == Decimal("100")
    assert result.metrics.total_fees == Decimal("10.57")
    assert result.metrics.final_equity == Decimal("10086.43")
    assert result.metrics.total_return_pct == Decimal("0.864300")
    assert result.metrics.max_drawdown_pct == Decimal("0")
    assert len(result.exit_attribution) == 1
    attribution = result.exit_attribution[0]
    assert attribution.signal_reason == "stop_loss"
    assert attribution.sell_order_count == 1
    assert attribution.filled_exit_count == 1
    assert attribution.profitable_exit_count == 1
    assert attribution.total_realized_pnl == Decimal("86.43")
    assert attribution.total_exit_fees == Decimal("5.56")
    assert attribution.win_rate_pct == Decimal("100")
    assert result.metrics.annualized_return_pct is not None
    assert result.metrics.annualized_return_pct > 0
    assert result.metrics.annualized_volatility_pct is not None
    assert result.metrics.annualized_volatility_pct > 0
    assert result.metrics.sharpe_ratio is not None
    assert result.metrics.sharpe_ratio > 0
    assert result.metrics.calmar_ratio is None
    assert result.assumptions


def test_backtest_trade_preserves_signal_reason_separately_from_execution_reason():
    signal_day = date(2026, 12, 18)
    buy_day = date(2026, 12, 21)
    order = BacktestOrder(
        signal_day,
        OrderRequest(
            "600000.SH",
            buy_day,
            OrderSide.BUY,
            100,
            signal_reason="technical_entry",
        ),
    )
    result = run_backtest(
        [order],
        sessions=[signal_day, buy_day],
        bars_by_date={
            buy_day: {
                "600000.SH": bar(
                    buy_day,
                    open_price="10",
                    high="10.80",
                    low="9.80",
                    close="10.50",
                )
            }
        },
        config=config(),
    )

    trade = result.trades[0]
    assert trade.signal_reason == "technical_entry"
    assert trade.result.reason == "open_price_with_configured_slippage"


def test_missing_order_bar_is_unfilled_and_stale_close_is_carried():
    signal_day = date(2026, 12, 18)
    buy_day = date(2026, 12, 21)
    stale_day = date(2026, 12, 22)
    orders = [
        BacktestOrder(
            signal_day,
            OrderRequest("600000.SH", buy_day, OrderSide.BUY, 100),
        ),
        BacktestOrder(
            buy_day,
            OrderRequest(
                "600000.SH",
                stale_day,
                OrderSide.SELL,
                100,
                signal_reason="trailing_stop",
            ),
        ),
    ]
    result = run_backtest(
        orders,
        sessions=[signal_day, buy_day, stale_day],
        bars_by_date={
            buy_day: {
                "600000.SH": bar(
                    buy_day,
                    open_price="10",
                    high="10.80",
                    low="9.80",
                    close="10.50",
                )
            },
            # No bar on stale_day: the sell is not filled and the last close is carried.
        },
        config=config(),
    )

    assert result.trades[0].result.status == ExecutionStatus.FILLED
    assert result.trades[1].result.status == ExecutionStatus.UNFILLED
    assert result.trades[1].result.reason == "missing_daily_bar"
    assert result.equity_curve[-1].stale_position_count == 1
    assert result.equity_curve[-1].equity == result.equity_curve[-2].equity
    assert result.metrics.unfilled_order_count == 1
    assert result.metrics.stale_position_days == 1
    assert result.metrics.annualized_return_pct is None
    assert result.metrics.annualized_volatility_pct is None
    assert result.metrics.sharpe_ratio is None
    assert result.metrics.calmar_ratio is None
    assert result.exit_attribution[0].signal_reason == "trailing_stop"
    assert result.exit_attribution[0].unfilled_exit_count == 1
    assert result.exit_attribution[0].filled_exit_count == 0
    assert result.exit_attribution[0].win_rate_pct is None


def test_orders_must_execute_on_the_next_open_session():
    first = date(2026, 12, 18)
    second = date(2026, 12, 21)
    third = date(2026, 12, 22)
    order = BacktestOrder(
        first,
        OrderRequest("600000.SH", third, OrderSide.BUY, 100),
    )
    with pytest.raises(ValueError, match="next open session"):
        run_backtest(
            [order],
            sessions=[first, second, third],
            bars_by_date={},
            config=config(),
        )


def test_sessions_must_be_sorted_and_unique():
    first = date(2026, 12, 18)
    second = date(2026, 12, 21)
    with pytest.raises(ValueError, match="unique and strictly increasing"):
        run_backtest(
            [],
            sessions=[second, first],
            bars_by_date={},
            config=config(),
        )


def test_backtest_result_carries_market_data_limitations():
    trade_date = date(2026, 12, 18)
    result = run_backtest(
        [],
        sessions=[trade_date],
        bars_by_date={},
        config=config(),
        input_limitations=("execution data uses a dataset-level cutoff",),
    )
    assert "execution data uses a dataset-level cutoff" in result.assumptions


def test_close_callback_schedules_only_next_session_and_retries_unfilled_sell():
    first = date(2026, 12, 18)
    buy_day = date(2026, 12, 21)
    blocked_day = date(2026, 12, 22)
    fill_day = date(2026, 12, 23)
    initial_order = BacktestOrder(
        first,
        OrderRequest("600000.SH", buy_day, OrderSide.BUY, 100),
    )
    calls = []

    def close_callback(state):
        calls.append(state.trade_date)
        if state.positions:
            assert state.next_session > state.trade_date
            assert state.positions[0].acquired_date == buy_day
            return (
                OrderRequest(
                    "600000.SH",
                    state.next_session,
                    OrderSide.SELL,
                    100,
                ),
            )
        return ()

    blocked_bar = DailyExecutionBar(
        instrument_id="600000.SH",
        trade_date=blocked_day,
        open_price=Decimal("10.50"),
        high=Decimal("10.50"),
        low=Decimal("10.50"),
        close=Decimal("10.50"),
        volume=100_000,
        tick_size=Decimal("0.01"),
        limit_state=LimitState.NORMAL,
        upper_limit=Decimal("11.55"),
        lower_limit=Decimal("9.45"),
        suspended=True,
    )
    result = run_backtest(
        [initial_order],
        sessions=[first, buy_day, blocked_day, fill_day],
        bars_by_date={
            buy_day: {
                "600000.SH": bar(
                    buy_day,
                    open_price="10",
                    high="10.50",
                    low="9.80",
                    close="10.20",
                )
            },
            blocked_day: {"600000.SH": blocked_bar},
            fill_day: {
                "600000.SH": bar(
                    fill_day,
                    open_price="10.40",
                    high="10.60",
                    low="10.20",
                    close="10.30",
                )
            },
        },
        config=config(),
        on_session_close=close_callback,
    )

    assert calls == [first, buy_day, blocked_day]
    assert [trade.result.status for trade in result.trades] == [
        ExecutionStatus.FILLED,
        ExecutionStatus.UNFILLED,
        ExecutionStatus.FILLED,
    ]
    assert result.trades[1].result.reason == "suspended"
    assert [trade.result.side for trade in result.trades] == [
        OrderSide.BUY,
        OrderSide.SELL,
        OrderSide.SELL,
    ]
    assert result.trades[1].signal_date == buy_day
    assert result.trades[2].signal_date == blocked_day
    assert result.metrics.order_count == 3
    assert result.metrics.unfilled_order_count == 1
    assert result.metrics.filled_order_count == 2
    assert result.trades[-1].result.status == ExecutionStatus.FILLED


def test_close_callback_rejects_same_day_or_skipped_session_orders():
    first = date(2026, 12, 18)
    second = date(2026, 12, 21)
    third = date(2026, 12, 22)

    def invalid_callback(state):
        return (
            OrderRequest(
                "600000.SH",
                third,
                OrderSide.BUY,
                100,
            ),
        )

    with pytest.raises(ValueError, match="next open session"):
        run_backtest(
            [],
            sessions=[first, second, third],
            bars_by_date={},
            config=config(),
            on_session_close=invalid_callback,
        )


def test_oos_metrics_exclude_warmup_trades_and_use_pretest_equity_baseline():
    warmup_signal = date(2026, 12, 18)
    warmup_buy = date(2026, 12, 21)
    test_signal = date(2026, 12, 22)
    test_sell = date(2026, 12, 23)
    orders = [
        BacktestOrder(
            warmup_signal,
            OrderRequest("600000.SH", warmup_buy, OrderSide.BUY, 100),
        ),
        BacktestOrder(
            test_signal,
            OrderRequest(
                "600000.SH",
                test_sell,
                OrderSide.SELL,
                100,
                signal_reason="stop_loss",
            ),
        ),
    ]
    result = run_backtest(
        orders,
        sessions=[warmup_signal, warmup_buy, test_signal, test_sell],
        bars_by_date={
            warmup_buy: {
                "600000.SH": bar(
                    warmup_buy,
                    open_price="10",
                    high="10.8",
                    low="9.8",
                    close="10.5",
                )
            },
            test_signal: {
                "600000.SH": bar(
                    test_signal,
                    open_price="11",
                    high="11.2",
                    low="10.8",
                    close="11",
                )
            },
            test_sell: {
                "600000.SH": bar(
                    test_sell,
                    open_price="11.8",
                    high="12",
                    low="11.7",
                    close="11.9",
                )
            },
        },
        config=config(),
        metrics_start_date=test_signal,
    )

    baseline = result.equity_curve[1].equity
    assert baseline is not None
    assert result.metrics.order_count == 1
    assert result.metrics.filled_order_count == 1
    assert len(result.exit_attribution) == 1
    assert result.exit_attribution[0].signal_reason == "stop_loss"
    assert result.metrics.annualized_return_pct is not None
    assert result.metrics.annualized_volatility_pct is not None
    assert result.metrics.sharpe_ratio is not None
    assert result.metrics.total_fees == result.trades[1].result.total_fees
    assert result.metrics.total_return_pct == (
        result.metrics.final_equity / baseline - Decimal("1")
    ) * Decimal("100")
    assert "immediately preceding close is the equity baseline" in " ".join(
        result.assumptions
    )


def test_oos_metrics_require_a_preceding_baseline_session():
    only_session = date(2026, 12, 18)
    with pytest.raises(ValueError, match="preceding baseline"):
        run_backtest(
            [],
            sessions=[only_session],
            bars_by_date={},
            config=config(),
            metrics_start_date=only_session,
        )


def test_backtest_trade_response_exposes_signal_reason():
    from agu.api.backtests import (
        BacktestExitAttributionResponse,
        BacktestTradeResponse,
    )

    response = BacktestTradeResponse(
        signal_date=date(2026, 12, 18),
        execution_date=date(2026, 12, 21),
        instrument_id="600000.SH",
        side="sell",
        status="filled",
        reason="open_price_with_configured_slippage",
        signal_reason="stop_loss",
        filled_quantity=100,
        fill_price=Decimal("9.00"),
        gross_notional=Decimal("900"),
        commission=Decimal("5"),
        stamp_tax=Decimal("0.45"),
        transfer_fee=Decimal("0.01"),
        total_fees=Decimal("5.46"),
        cash_delta=Decimal("894.54"),
        realized_pnl=Decimal("-105.46"),
    )

    assert response.signal_reason == "stop_loss"
    attribution = BacktestExitAttributionResponse(
        signal_reason="stop_loss",
        sell_order_count=1,
        filled_exit_count=1,
        unfilled_exit_count=0,
        rejected_exit_count=0,
        profitable_exit_count=1,
        losing_exit_count=0,
        total_realized_pnl=Decimal("86.43"),
        total_exit_fees=Decimal("5.56"),
        win_rate_pct=Decimal("100"),
        average_realized_pnl=Decimal("86.43"),
    )
    assert attribution.win_rate_pct == Decimal("100")


def test_risk_metrics_report_zero_volatility_and_withhold_undefined_sharpe():
    sessions = (
        date(2026, 12, 18),
        date(2026, 12, 21),
        date(2026, 12, 22),
    )
    result = run_backtest(
        [],
        sessions=sessions,
        bars_by_date={},
        config=config(),
    )

    assert result.metrics.annualized_return_pct == Decimal("0")
    assert result.metrics.annualized_volatility_pct == Decimal("0")
    assert result.metrics.sharpe_ratio is None
    assert result.metrics.calmar_ratio is None
