"""HTTP API for running explicit-order A-share backtests."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from agu.backtest import BacktestConfig, BacktestOrder, run_backtest
from agu.backtest_data import load_execution_market_data
from agu.config import Settings
from agu.execution import (
    ExecutionCostConfig,
    ExecutionStatus,
    OrderRequest,
    OrderSide,
)
from agu.storage import open_database


class BacktestOrderInput(BaseModel):
    signal_date: date
    execution_date: date
    instrument_id: str = Field(min_length=1, max_length=32)
    side: OrderSide
    quantity: int = Field(gt=0)
    lot_size: int = Field(default=100, gt=0)


class BacktestRunRequest(BaseModel):
    instrument_ids: list[str] = Field(min_length=1, max_length=5000)
    start_date: date
    end_date: date
    data_asof: datetime
    initial_cash: Decimal = Field(gt=0)
    commission_rate: Decimal = Field(ge=0)
    minimum_commission: Decimal = Field(ge=0)
    stamp_tax_rate: Decimal = Field(ge=0)
    transfer_fee_rate: Decimal = Field(ge=0)
    slippage_bps: Decimal = Field(ge=0)
    orders: list[BacktestOrderInput] = Field(min_length=1, max_length=20000)


class BacktestCoverageResponse(BaseModel):
    requested_instruments: int
    master_available_instruments: int
    missing_master_count: int
    ambiguous_master_count: int
    not_yet_listed_count: int
    delisted_count: int
    unknown_listing_date_count: int
    missing_bar_count: int
    ambiguous_bar_count: int
    missing_classification_count: int
    ambiguous_classification_count: int
    listing_date_conflict_count: int
    missing_previous_close_count: int
    missing_price_rule_count: int
    ambiguous_price_rule_count: int
    invalid_bar_count: int
    unknown_limit_count: int


class BacktestMetricsResponse(BaseModel):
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


class BacktestTradeResponse(BaseModel):
    signal_date: date
    execution_date: date
    instrument_id: str
    side: str
    status: str
    reason: str
    filled_quantity: int
    fill_price: Decimal | None
    gross_notional: Decimal
    commission: Decimal
    stamp_tax: Decimal
    transfer_fee: Decimal
    total_fees: Decimal
    cash_delta: Decimal
    realized_pnl: Decimal | None


class BacktestEquityResponse(BaseModel):
    trade_date: date
    cash: Decimal
    market_value: Decimal | None
    equity: Decimal | None
    stale_position_count: int
    unpriced_position_count: int


class BacktestRunResponse(BaseModel):
    data_asof: datetime
    start_date: date
    end_date: date
    session_count: int
    coverage: BacktestCoverageResponse
    metrics: BacktestMetricsResponse
    trades: list[BacktestTradeResponse]
    equity_curve: list[BacktestEquityResponse]
    warnings: list[str]
    assumptions: list[str]


def build_backtests_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/backtests", tags=["backtests"])

    @router.post("/run", response_model=BacktestRunResponse)
    def run_explicit_order_backtest(
        request: BacktestRunRequest,
    ) -> BacktestRunResponse:
        database_path = settings.data_dir / "agu.duckdb"
        if not database_path.is_file():
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            )
        if request.start_date > request.end_date:
            raise HTTPException(
                status_code=422,
                detail="start_date must not be after end_date.",
            )
        if request.data_asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="data_asof must be timezone-aware.",
            )
        requested_ids = set(request.instrument_ids)
        if any(order.instrument_id not in requested_ids for order in request.orders):
            raise HTTPException(
                status_code=422,
                detail="Every order instrument_id must be included in instrument_ids.",
            )

        try:
            connection = open_database(settings, read_only=True)
        except (FileNotFoundError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            market_data = load_execution_market_data(
                connection,
                request.instrument_ids,
                start_date=request.start_date,
                end_date=request.end_date,
                asof=request.data_asof,
            )
            orders = [
                BacktestOrder(
                    signal_date=item.signal_date,
                    order=OrderRequest(
                        instrument_id=item.instrument_id,
                        trade_date=item.execution_date,
                        side=item.side,
                        quantity=item.quantity,
                        lot_size=item.lot_size,
                    ),
                )
                for item in request.orders
            ]
            result = run_backtest(
                orders,
                sessions=market_data.sessions,
                bars_by_date=market_data.bars_by_date,
                config=BacktestConfig(
                    initial_cash=request.initial_cash,
                    execution_costs=ExecutionCostConfig(
                        commission_rate=request.commission_rate,
                        minimum_commission=request.minimum_commission,
                        stamp_tax_rate=request.stamp_tax_rate,
                        transfer_fee_rate=request.transfer_fee_rate,
                        slippage_bps=request.slippage_bps,
                    ),
                ),
                input_limitations=(*market_data.limitations, *market_data.warnings),
            )
        except LookupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

        coverage = BacktestCoverageResponse(
            requested_instruments=market_data.requested_instruments,
            master_available_instruments=market_data.master_available_instruments,
            missing_master_count=market_data.missing_master_count,
            ambiguous_master_count=market_data.ambiguous_master_count,
            not_yet_listed_count=market_data.not_yet_listed_count,
            delisted_count=market_data.delisted_count,
            unknown_listing_date_count=market_data.unknown_listing_date_count,
            missing_bar_count=market_data.missing_bar_count,
            ambiguous_bar_count=market_data.ambiguous_bar_count,
            missing_classification_count=market_data.missing_classification_count,
            ambiguous_classification_count=market_data.ambiguous_classification_count,
            listing_date_conflict_count=market_data.listing_date_conflict_count,
            missing_previous_close_count=market_data.missing_previous_close_count,
            missing_price_rule_count=market_data.missing_price_rule_count,
            ambiguous_price_rule_count=market_data.ambiguous_price_rule_count,
            invalid_bar_count=market_data.invalid_bar_count,
            unknown_limit_count=market_data.unknown_limit_count,
        )
        metrics = BacktestMetricsResponse(
            order_count=result.metrics.order_count,
            filled_order_count=result.metrics.filled_order_count,
            unfilled_order_count=result.metrics.unfilled_order_count,
            rejected_order_count=result.metrics.rejected_order_count,
            fill_rate_pct=result.metrics.fill_rate_pct,
            total_fees=result.metrics.total_fees,
            final_equity=result.metrics.final_equity,
            total_return_pct=result.metrics.total_return_pct,
            max_drawdown_pct=result.metrics.max_drawdown_pct,
            stale_position_days=result.metrics.stale_position_days,
            unpriced_position_days=result.metrics.unpriced_position_days,
        )
        trades = [
            BacktestTradeResponse(
                signal_date=trade.signal_date,
                execution_date=trade.execution_date,
                instrument_id=trade.result.instrument_id,
                side=trade.result.side.value,
                status=trade.result.status.value,
                reason=trade.result.reason,
                filled_quantity=trade.result.filled_quantity,
                fill_price=trade.result.fill_price,
                gross_notional=trade.result.gross_notional,
                commission=trade.result.commission,
                stamp_tax=trade.result.stamp_tax,
                transfer_fee=trade.result.transfer_fee,
                total_fees=trade.result.total_fees,
                cash_delta=trade.result.cash_delta,
                realized_pnl=trade.result.realized_pnl,
            )
            for trade in result.trades
        ]
        equity_curve = [
            BacktestEquityResponse(
                trade_date=snapshot.trade_date,
                cash=snapshot.cash,
                market_value=snapshot.market_value,
                equity=snapshot.equity,
                stale_position_count=snapshot.stale_position_count,
                unpriced_position_count=snapshot.unpriced_position_count,
            )
            for snapshot in result.equity_curve
        ]
        return BacktestRunResponse(
            data_asof=market_data.asof,
            start_date=request.start_date,
            end_date=request.end_date,
            session_count=len(market_data.sessions),
            coverage=coverage,
            metrics=metrics,
            trades=trades,
            equity_curve=equity_curve,
            warnings=list(market_data.warnings),
            assumptions=list(result.assumptions),
        )

    return router
