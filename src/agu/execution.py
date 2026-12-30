"""Conservative A-share opening-price execution model and T+1 portfolio ledger.

This is a deterministic research fill assumption, not a broker simulator. Daily
OHLCV cannot prove opening-auction queue priority or actual executable liquidity.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

from agu.price_limits import LimitState


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class ExecutionStatus(StrEnum):
    FILLED = "filled"
    UNFILLED = "unfilled"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class ExecutionCostConfig:
    commission_rate: Decimal
    minimum_commission: Decimal
    stamp_tax_rate: Decimal
    transfer_fee_rate: Decimal
    slippage_bps: Decimal

    def __post_init__(self) -> None:
        rates = (
            self.commission_rate,
            self.stamp_tax_rate,
            self.transfer_fee_rate,
            self.slippage_bps,
        )
        if any(value < 0 for value in rates):
            raise ValueError("execution rates and slippage must be non-negative")
        if self.minimum_commission < 0:
            raise ValueError("minimum_commission must be non-negative")


@dataclass(frozen=True, slots=True)
class OrderRequest:
    instrument_id: str
    trade_date: date
    side: OrderSide
    quantity: int
    lot_size: int = 100
    signal_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.instrument_id.strip():
            raise ValueError("instrument_id cannot be empty")
        if self.quantity <= 0 or self.lot_size <= 0:
            raise ValueError("quantity and lot_size must be positive")
        if self.signal_reason is not None and not self.signal_reason.strip():
            raise ValueError("signal_reason cannot be empty")


@dataclass(frozen=True, slots=True)
class DailyExecutionBar:
    instrument_id: str
    trade_date: date
    open_price: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    tick_size: Decimal
    limit_state: LimitState
    upper_limit: Decimal | None = None
    lower_limit: Decimal | None = None
    suspended: bool = False

    def __post_init__(self) -> None:
        prices = (self.open_price, self.high, self.low, self.close)
        if any(price <= 0 for price in prices):
            raise ValueError("OHLC prices must be positive")
        if self.high < max(self.open_price, self.close, self.low):
            raise ValueError("high is inconsistent with OHLC")
        if self.low > min(self.open_price, self.close, self.high):
            raise ValueError("low is inconsistent with OHLC")
        if self.volume < 0 or self.tick_size <= 0:
            raise ValueError("volume must be non-negative and tick_size positive")
        if self.upper_limit is not None and self.lower_limit is not None:
            if self.upper_limit <= self.lower_limit:
                raise ValueError("upper_limit must exceed lower_limit")
        if (
            self.limit_state not in {LimitState.NO_LIMIT, LimitState.UNKNOWN}
            and (self.upper_limit is None or self.lower_limit is None)
        ):
            raise ValueError("known price-limit states require both limit prices")


@dataclass(frozen=True, slots=True)
class PositionLot:
    instrument_id: str
    acquired_date: date
    quantity: int
    cost_basis_per_share: Decimal

    def __post_init__(self) -> None:
        if not self.instrument_id.strip() or self.quantity <= 0:
            raise ValueError("position lot instrument and quantity are required")
        if self.cost_basis_per_share <= 0:
            raise ValueError("cost_basis_per_share must be positive")


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    status: ExecutionStatus
    reason: str
    instrument_id: str
    trade_date: date
    side: OrderSide
    filled_quantity: int
    fill_price: Decimal | None
    gross_notional: Decimal
    commission: Decimal
    stamp_tax: Decimal
    transfer_fee: Decimal
    cash_delta: Decimal
    realized_pnl: Decimal | None = None

    @property
    def total_fees(self) -> Decimal:
        return self.commission + self.stamp_tax + self.transfer_fee


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _round_to_tick(price: Decimal, tick_size: Decimal, side: OrderSide) -> Decimal:
    rounding = ROUND_CEILING if side == OrderSide.BUY else ROUND_FLOOR
    units = (price / tick_size).quantize(Decimal("1"), rounding=rounding)
    return (units * tick_size).quantize(tick_size)


def _empty_result(
    order: OrderRequest,
    status: ExecutionStatus,
    reason: str,
) -> ExecutionResult:
    zero = Decimal("0")
    return ExecutionResult(
        status=status,
        reason=reason,
        instrument_id=order.instrument_id,
        trade_date=order.trade_date,
        side=order.side,
        filled_quantity=0,
        fill_price=None,
        gross_notional=zero,
        commission=zero,
        stamp_tax=zero,
        transfer_fee=zero,
        cash_delta=zero,
    )


def _available_quantity(
    lots: list[PositionLot],
    instrument_id: str,
    trade_date: date,
) -> tuple[int, int]:
    total = sum(
        lot.quantity for lot in lots if lot.instrument_id == instrument_id
    )
    sellable = sum(
        lot.quantity
        for lot in lots
        if lot.instrument_id == instrument_id and lot.acquired_date < trade_date
    )
    return total, sellable


def _simulate_open_fill(
    order: OrderRequest,
    bar: DailyExecutionBar | None,
    config: ExecutionCostConfig,
    *,
    cash: Decimal,
    lots: list[PositionLot],
) -> ExecutionResult:
    if bar is None:
        return _empty_result(order, ExecutionStatus.UNFILLED, "missing_daily_bar")
    if bar.instrument_id != order.instrument_id or bar.trade_date != order.trade_date:
        return _empty_result(order, ExecutionStatus.REJECTED, "bar_order_mismatch")
    if bar.suspended:
        return _empty_result(order, ExecutionStatus.UNFILLED, "suspended")
    if bar.volume <= 0:
        return _empty_result(order, ExecutionStatus.UNFILLED, "no_traded_volume")
    if bar.limit_state == LimitState.UNKNOWN:
        return _empty_result(order, ExecutionStatus.UNFILLED, "unknown_price_limit_rule")
    if bar.limit_state == LimitState.ONE_WORD_LIMIT_UP and order.side == OrderSide.BUY:
        return _empty_result(order, ExecutionStatus.UNFILLED, "one_word_limit_no_fill_assumed")
    if bar.limit_state == LimitState.ONE_WORD_LIMIT_DOWN and order.side == OrderSide.SELL:
        return _empty_result(order, ExecutionStatus.UNFILLED, "one_word_limit_no_fill_assumed")
    if bar.limit_state != LimitState.NO_LIMIT:
        if bar.upper_limit is None or bar.lower_limit is None:
            return _empty_result(
                order, ExecutionStatus.UNFILLED, "unknown_price_limit_bounds"
            )
        if order.side == OrderSide.BUY and bar.open_price >= bar.upper_limit:
            return _empty_result(
                order, ExecutionStatus.UNFILLED, "opening_at_price_limit"
            )
        if order.side == OrderSide.SELL and bar.open_price <= bar.lower_limit:
            return _empty_result(
                order, ExecutionStatus.UNFILLED, "opening_at_price_limit"
            )

    if order.side == OrderSide.BUY:
        if order.quantity % order.lot_size:
            return _empty_result(order, ExecutionStatus.REJECTED, "invalid_buy_lot_size")
        raw_price = bar.open_price * (
            Decimal("1") + config.slippage_bps / Decimal("10000")
        )
        fill_price = _round_to_tick(raw_price, bar.tick_size, OrderSide.BUY)
        if bar.limit_state != LimitState.NO_LIMIT:
            if bar.upper_limit is None or bar.lower_limit is None:
                return _empty_result(
                    order, ExecutionStatus.UNFILLED, "unknown_price_limit_bounds"
                )
            if fill_price > bar.upper_limit or fill_price < bar.lower_limit:
                return _empty_result(
                    order, ExecutionStatus.UNFILLED, "slippage_crosses_price_limit"
                )

        notional = fill_price * order.quantity
        commission = _money(
            max(config.minimum_commission, notional * config.commission_rate)
        )
        transfer_fee = _money(notional * config.transfer_fee_rate)
        total_cost = notional + commission + transfer_fee
        if total_cost > cash:
            return _empty_result(order, ExecutionStatus.REJECTED, "insufficient_cash")
        return ExecutionResult(
            status=ExecutionStatus.FILLED,
            reason="open_price_with_configured_slippage",
            instrument_id=order.instrument_id,
            trade_date=order.trade_date,
            side=order.side,
            filled_quantity=order.quantity,
            fill_price=fill_price,
            gross_notional=notional,
            commission=commission,
            stamp_tax=Decimal("0"),
            transfer_fee=transfer_fee,
            cash_delta=-total_cost,
        )

    total_position, sellable_quantity = _available_quantity(
        lots, order.instrument_id, order.trade_date
    )
    if order.quantity > total_position:
        return _empty_result(
            order, ExecutionStatus.REJECTED, "insufficient_position"
        )
    if order.quantity > sellable_quantity:
        return _empty_result(
            order, ExecutionStatus.REJECTED, "t_plus_one_restriction"
        )
    if order.quantity % order.lot_size and order.quantity != sellable_quantity:
        return _empty_result(order, ExecutionStatus.REJECTED, "invalid_sell_lot_size")
    raw_price = bar.open_price * (
        Decimal("1") - config.slippage_bps / Decimal("10000")
    )
    fill_price = _round_to_tick(raw_price, bar.tick_size, OrderSide.SELL)
    if bar.limit_state != LimitState.NO_LIMIT:
        if bar.upper_limit is None or bar.lower_limit is None:
            return _empty_result(
                order, ExecutionStatus.UNFILLED, "unknown_price_limit_bounds"
            )
        if fill_price > bar.upper_limit or fill_price < bar.lower_limit:
            return _empty_result(
                order, ExecutionStatus.UNFILLED, "slippage_crosses_price_limit"
            )

    notional = fill_price * order.quantity
    commission = _money(
        max(config.minimum_commission, notional * config.commission_rate)
    )
    stamp_tax = _money(notional * config.stamp_tax_rate)
    transfer_fee = _money(notional * config.transfer_fee_rate)
    net_proceeds = notional - commission - stamp_tax - transfer_fee
    if cash + net_proceeds < 0:
        return _empty_result(order, ExecutionStatus.REJECTED, "insufficient_cash_for_fees")
    return ExecutionResult(
        status=ExecutionStatus.FILLED,
        reason="open_price_with_configured_slippage",
        instrument_id=order.instrument_id,
        trade_date=order.trade_date,
        side=order.side,
        filled_quantity=order.quantity,
        fill_price=fill_price,
        gross_notional=notional,
        commission=commission,
        stamp_tax=stamp_tax,
        transfer_fee=transfer_fee,
        cash_delta=net_proceeds,
    )


@dataclass(slots=True)
class PortfolioLedger:
    cash: Decimal
    lots: list[PositionLot] = field(default_factory=list)
    fills: list[ExecutionResult] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.cash < 0:
            raise ValueError("initial cash must be non-negative")

    def position_quantity(self, instrument_id: str) -> int:
        return sum(
            lot.quantity for lot in self.lots if lot.instrument_id == instrument_id
        )

    def sellable_quantity(self, instrument_id: str, trade_date: date) -> int:
        return _available_quantity(
            self.lots, instrument_id, trade_date
        )[1]

    def apply_order(
        self,
        order: OrderRequest,
        bar: DailyExecutionBar | None,
        config: ExecutionCostConfig,
    ) -> ExecutionResult:
        result = _simulate_open_fill(
            order,
            bar,
            config,
            cash=self.cash,
            lots=self.lots,
        )
        if result.status != ExecutionStatus.FILLED:
            self.fills.append(result)
            return result

        if order.side == OrderSide.BUY:
            assert result.fill_price is not None
            cost_basis = (
                result.gross_notional + result.total_fees
            ) / result.filled_quantity
            self.lots.append(
                PositionLot(
                    instrument_id=order.instrument_id,
                    acquired_date=order.trade_date,
                    quantity=result.filled_quantity,
                    cost_basis_per_share=cost_basis,
                )
            )
            self.cash += result.cash_delta
        else:
            assert result.fill_price is not None
            remaining = result.filled_quantity
            realized_pnl = Decimal("0")
            updated_lots: list[PositionLot] = []
            for lot in sorted(self.lots, key=lambda item: item.acquired_date):
                if (
                    lot.instrument_id == order.instrument_id
                    and lot.acquired_date < order.trade_date
                    and remaining > 0
                ):
                    consumed = min(lot.quantity, remaining)
                    realized_pnl += consumed * (
                        result.fill_price - lot.cost_basis_per_share
                    )
                    remaining -= consumed
                    if lot.quantity > consumed:
                        updated_lots.append(
                            replace(lot, quantity=lot.quantity - consumed)
                        )
                else:
                    updated_lots.append(lot)
            if remaining:
                raise RuntimeError("sellable position changed during order application")
            self.lots = updated_lots
            self.cash += result.cash_delta
            result = replace(result, realized_pnl=_money(realized_pnl - result.total_fees))
        self.fills.append(result)
        return result
