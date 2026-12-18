from datetime import date
from decimal import Decimal

from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    ExecutionStatus,
    OrderRequest,
    OrderSide,
    PortfolioLedger,
    PositionLot,
)
from agu.price_limits import LimitState


def costs(slippage="10"):
    return ExecutionCostConfig(
        commission_rate=Decimal("0.0003"),
        minimum_commission=Decimal("5"),
        stamp_tax_rate=Decimal("0.0005"),
        transfer_fee_rate=Decimal("0.00001"),
        slippage_bps=Decimal(slippage),
    )


def normal_bar(
    trade_date,
    *,
    instrument_id="600000.SH",
    open_price="10",
    high="10.50",
    low="9.80",
    close="10.20",
    upper="11",
    lower="9",
):
    return DailyExecutionBar(
        instrument_id=instrument_id,
        trade_date=trade_date,
        open_price=Decimal(open_price),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=100_000,
        tick_size=Decimal("0.01"),
        limit_state=LimitState.NORMAL,
        upper_limit=Decimal(upper),
        lower_limit=Decimal(lower),
    )


def test_buy_sell_cash_fees_and_t_plus_one_ledger():
    first_day = date(2026, 12, 18)
    next_day = date(2026, 12, 21)
    ledger = PortfolioLedger(cash=Decimal("10000"))

    buy = ledger.apply_order(
        OrderRequest("600000.SH", first_day, OrderSide.BUY, 100),
        normal_bar(first_day),
        costs(),
    )
    assert buy.status == ExecutionStatus.FILLED
    assert buy.fill_price == Decimal("10.01")
    assert buy.gross_notional == Decimal("1001.00")
    assert buy.commission == Decimal("5.00")
    assert buy.transfer_fee == Decimal("0.01")
    assert buy.cash_delta == Decimal("-1006.01")
    assert ledger.cash == Decimal("8993.99")
    assert ledger.position_quantity("600000.SH") == 100

    same_day_sell = ledger.apply_order(
        OrderRequest("600000.SH", first_day, OrderSide.SELL, 100),
        normal_bar(
            first_day,
            open_price="10.20",
            high="10.30",
            low="10.10",
            close="10.20",
            upper="11.22",
            lower="9.18",
        ),
        costs(),
    )
    assert same_day_sell.status == ExecutionStatus.REJECTED
    assert same_day_sell.reason == "t_plus_one_restriction"
    assert ledger.position_quantity("600000.SH") == 100

    sell_bar = normal_bar(
        next_day,
        open_price="10.50",
        high="10.70",
        low="10.40",
        close="10.60",
        upper="11.55",
        lower="9.45",
    )
    sell = ledger.apply_order(
        OrderRequest("600000.SH", next_day, OrderSide.SELL, 100),
        sell_bar,
        costs(),
    )
    assert sell.status == ExecutionStatus.FILLED
    assert sell.fill_price == Decimal("10.48")
    assert sell.commission == Decimal("5.00")
    assert sell.stamp_tax == Decimal("0.52")
    assert sell.transfer_fee == Decimal("0.01")
    assert sell.cash_delta == Decimal("1042.47")
    assert sell.realized_pnl == Decimal("36.46")
    assert ledger.cash == Decimal("10036.46")
    assert ledger.position_quantity("600000.SH") == 0


def test_one_word_limits_suspension_and_unknown_rules_never_assume_fills():
    trade_date = date(2026, 12, 18)
    ledger = PortfolioLedger(
        cash=Decimal("100000"),
        lots=[
            PositionLot(
                "600000.SH",
                date(2026, 12, 17),
                100,
                Decimal("10"),
            )
        ],
    )
    one_word_up = DailyExecutionBar(
        "600000.SH", trade_date,
        Decimal("11"), Decimal("11"), Decimal("11"), Decimal("11"),
        100_000, Decimal("0.01"), LimitState.ONE_WORD_LIMIT_UP,
        Decimal("11"), Decimal("9"),
    )
    buy = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 100),
        one_word_up,
        costs(),
    )
    assert buy.status == ExecutionStatus.UNFILLED
    assert buy.reason == "one_word_limit_no_fill_assumed"

    one_word_down = DailyExecutionBar(
        "600000.SH", trade_date,
        Decimal("9"), Decimal("9"), Decimal("9"), Decimal("9"),
        100_000, Decimal("0.01"), LimitState.ONE_WORD_LIMIT_DOWN,
        Decimal("11"), Decimal("9"),
    )
    sell = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.SELL, 100),
        one_word_down,
        costs(),
    )
    assert sell.status == ExecutionStatus.UNFILLED

    unknown = normal_bar(trade_date)
    unknown = DailyExecutionBar(
        unknown.instrument_id,
        unknown.trade_date,
        unknown.open_price,
        unknown.high,
        unknown.low,
        unknown.close,
        unknown.volume,
        unknown.tick_size,
        LimitState.UNKNOWN,
    )
    result = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 100),
        unknown,
        costs(),
    )
    assert result.status == ExecutionStatus.UNFILLED
    assert result.reason == "unknown_price_limit_rule"


def test_opening_at_either_price_limit_is_not_assumed_filled():
    trade_date = date(2026, 12, 18)
    ledger = PortfolioLedger(
        cash=Decimal("100000"),
        lots=[
            PositionLot(
                "600000.SH",
                date(2026, 12, 17),
                100,
                Decimal("10"),
            )
        ],
    )
    upper_locked = DailyExecutionBar(
        "600000.SH",
        trade_date,
        Decimal("11"),
        Decimal("11"),
        Decimal("10.80"),
        Decimal("11"),
        100_000,
        Decimal("0.01"),
        LimitState.LIMIT_UP,
        Decimal("11"),
        Decimal("9"),
    )
    lower_locked = DailyExecutionBar(
        "600000.SH",
        trade_date,
        Decimal("9"),
        Decimal("9.20"),
        Decimal("9"),
        Decimal("9"),
        100_000,
        Decimal("0.01"),
        LimitState.LIMIT_DOWN,
        Decimal("11"),
        Decimal("9"),
    )
    buy = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 100),
        upper_locked,
        costs(),
    )
    sell = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.SELL, 100),
        lower_locked,
        costs(),
    )
    assert buy.status == ExecutionStatus.UNFILLED
    assert sell.status == ExecutionStatus.UNFILLED
    assert buy.reason == sell.reason == "opening_at_price_limit"


def test_no_limit_first_session_can_fill_without_price_bounds():
    trade_date = date(2026, 12, 18)
    bar = DailyExecutionBar(
        "688001.SH",
        trade_date,
        Decimal("20"),
        Decimal("21"),
        Decimal("19"),
        Decimal("20.5"),
        50_000,
        Decimal("0.01"),
        LimitState.NO_LIMIT,
    )
    ledger = PortfolioLedger(cash=Decimal("10000"))
    result = ledger.apply_order(
        OrderRequest("688001.SH", trade_date, OrderSide.BUY, 200, lot_size=200),
        bar,
        costs(slippage="0"),
    )
    assert result.status == ExecutionStatus.FILLED
    assert result.fill_price == Decimal("20.00")


def test_order_validation_and_insufficient_cash_or_position():
    trade_date = date(2026, 12, 18)
    bar = normal_bar(trade_date)
    poor = PortfolioLedger(cash=Decimal("100"))
    insufficient_cash = poor.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 100),
        bar,
        costs(),
    )
    assert insufficient_cash.status == ExecutionStatus.REJECTED
    assert insufficient_cash.reason == "insufficient_cash"

    invalid_lot = poor.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 150),
        bar,
        costs(),
    )
    assert invalid_lot.status == ExecutionStatus.REJECTED
    assert invalid_lot.reason == "invalid_buy_lot_size"

    next_day = date(2026, 12, 21)
    insufficient_position = poor.apply_order(
        OrderRequest("600000.SH", next_day, OrderSide.SELL, 100),
        normal_bar(next_day),
        costs(),
    )
    assert insufficient_position.status == ExecutionStatus.REJECTED
    assert insufficient_position.reason == "insufficient_position"


def test_missing_bar_and_suspension_are_unfilled():
    trade_date = date(2026, 12, 18)
    ledger = PortfolioLedger(cash=Decimal("10000"))
    missing = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 100),
        None,
        costs(),
    )
    assert missing.status == ExecutionStatus.UNFILLED
    assert missing.reason == "missing_daily_bar"

    suspended_bar = DailyExecutionBar(
        "600000.SH",
        trade_date,
        Decimal("10"),
        Decimal("10"),
        Decimal("10"),
        Decimal("10"),
        0,
        Decimal("0.01"),
        LimitState.NORMAL,
        Decimal("11"),
        Decimal("9"),
        suspended=True,
    )
    suspended = ledger.apply_order(
        OrderRequest("600000.SH", trade_date, OrderSide.BUY, 100),
        suspended_bar,
        costs(),
    )
    assert suspended.status == ExecutionStatus.UNFILLED
    assert suspended.reason == "suspended"
