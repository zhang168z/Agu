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
            OrderRequest("600000.SH", sell_day, OrderSide.SELL, 100),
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
    assert result.assumptions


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
            OrderRequest("600000.SH", stale_day, OrderSide.SELL, 100),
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
