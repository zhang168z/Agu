"""HTTP API for running explicit-order A-share backtests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from agu.backtest import (
    BacktestConfig,
    BacktestOrder,
    DailyEquitySnapshot,
    run_backtest,
)
from agu.backtest_data import (
    load_benchmark_closes,
    load_execution_market_data,
)
from agu.benchmark import BenchmarkComparison, compare_to_benchmark
from agu.config import Settings
from agu.execution import (
    ExecutionCostConfig,
    OrderRequest,
    OrderSide,
)
from agu.storage import DatabaseBusyError, InsufficientDiskSpaceError, open_api_database
from agu.technical_strategy import (
    TechnicalMomentumConfig,
    replay_technical_momentum_execution,
    run_technical_momentum_backtest,
)
from agu.walk_forward import run_technical_momentum_walk_forward


class BacktestOrderInput(BaseModel):
    signal_date: date
    execution_date: date
    instrument_id: str = Field(min_length=1, max_length=32)
    side: OrderSide
    quantity: int = Field(gt=0)
    lot_size: int = Field(default=100, gt=0)
    signal_reason: str | None = Field(default=None, min_length=1, max_length=64)


class BacktestRunRequest(BaseModel):
    instrument_ids: list[str] = Field(min_length=1, max_length=1000)
    benchmark_index_id: str = Field(default="000300.SH", min_length=1, max_length=32)
    start_date: date
    end_date: date
    data_asof: datetime
    initial_cash: Decimal = Field(gt=0)
    commission_rate: Decimal = Field(ge=0)
    minimum_commission: Decimal = Field(ge=0)
    stamp_tax_rate: Decimal = Field(ge=0)
    transfer_fee_rate: Decimal = Field(ge=0)
    slippage_bps: Decimal = Field(ge=0)
    orders: list[BacktestOrderInput] = Field(min_length=1, max_length=10000)


class BacktestCoverageResponse(BaseModel):
    requested_instruments: int
    master_available_instruments: int
    missing_master_count: int
    ambiguous_master_count: int
    missing_master_session_count: int
    ambiguous_master_session_count: int
    not_yet_listed_count: int
    delisted_count: int
    inactive_status_count: int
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
    annualized_return_pct: Decimal | None
    annualized_volatility_pct: Decimal | None
    sharpe_ratio: Decimal | None
    calmar_ratio: Decimal | None
    stale_position_days: int
    unpriced_position_days: int


class BacktestExitAttributionResponse(BaseModel):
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


class BacktestBenchmarkResponse(BaseModel):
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


def _metrics_response(metrics) -> BacktestMetricsResponse:
    return BacktestMetricsResponse(
        order_count=metrics.order_count,
        filled_order_count=metrics.filled_order_count,
        unfilled_order_count=metrics.unfilled_order_count,
        rejected_order_count=metrics.rejected_order_count,
        fill_rate_pct=metrics.fill_rate_pct,
        total_fees=metrics.total_fees,
        final_equity=metrics.final_equity,
        total_return_pct=metrics.total_return_pct,
        max_drawdown_pct=metrics.max_drawdown_pct,
        annualized_return_pct=metrics.annualized_return_pct,
        annualized_volatility_pct=metrics.annualized_volatility_pct,
        sharpe_ratio=metrics.sharpe_ratio,
        calmar_ratio=metrics.calmar_ratio,
        stale_position_days=metrics.stale_position_days,
        unpriced_position_days=metrics.unpriced_position_days,
    )


def _benchmark_response(
    comparison: BenchmarkComparison,
) -> BacktestBenchmarkResponse:
    return BacktestBenchmarkResponse(
        index_id=comparison.index_id,
        observation_count=comparison.observation_count,
        benchmark_total_return_pct=comparison.benchmark_total_return_pct,
        benchmark_annualized_return_pct=comparison.benchmark_annualized_return_pct,
        excess_return_pct=comparison.excess_return_pct,
        beta=comparison.beta,
        tracking_error_pct=comparison.tracking_error_pct,
        information_ratio=comparison.information_ratio,
        available=comparison.available,
        unavailable_reason=comparison.unavailable_reason,
    )


class BacktestTradeResponse(BaseModel):
    signal_date: date
    execution_date: date
    instrument_id: str
    side: str
    status: str
    reason: str
    signal_reason: str | None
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
    benchmark_comparison: BacktestBenchmarkResponse
    trades: list[BacktestTradeResponse]
    exit_attribution: list[BacktestExitAttributionResponse]
    equity_curve: list[BacktestEquityResponse]
    warnings: list[str]
    assumptions: list[str]


class TechnicalMomentumBacktestRequest(BaseModel):
    benchmark_index_id: str = Field(default="000300.SH", min_length=1, max_length=32)
    start_date: date
    end_date: date
    data_asof: datetime
    initial_cash: Decimal = Field(gt=0)
    max_positions: int = Field(default=10, ge=1, le=50)
    allocation_fraction: Decimal = Field(default=Decimal("0.10"), gt=0, le=1)
    cash_buffer_fraction: Decimal = Field(default=Decimal("0.05"), ge=0, lt=Decimal("0.5"))
    minimum_score: int = Field(default=4, ge=-5, le=10)
    signal_frequency_sessions: int = Field(default=5, ge=1, le=60)
    lookback_sessions: int = Field(default=120, ge=60, le=250)
    screen_limit: int = Field(default=200, ge=1, le=200)
    stop_loss_fraction: Decimal = Field(default=Decimal("0.08"), gt=0, lt=1)
    trailing_stop_fraction: Decimal = Field(default=Decimal("0.15"), gt=0, lt=1)
    max_holding_sessions: int = Field(default=60, ge=1, le=250)
    trend_exit_sessions: int = Field(default=20, ge=5, le=60)
    rebalance_every_screens: int = Field(default=4, ge=1, le=20)
    lot_size: int = Field(default=100, gt=0)
    exchanges: list[str] = Field(
        default_factory=lambda: ["SH", "SZ", "BJ"],
        min_length=1,
        max_length=3,
    )
    commission_rate: Decimal = Field(default=Decimal("0.0003"), ge=0)
    minimum_commission: Decimal = Field(default=Decimal("5"), ge=0)
    stamp_tax_rate: Decimal = Field(default=Decimal("0.0005"), ge=0)
    transfer_fee_rate: Decimal = Field(default=Decimal("0.00001"), ge=0)
    slippage_bps: Decimal = Field(default=Decimal("10"), ge=0)


class TechnicalSignalResponse(BaseModel):
    signal_date: date
    decision_asof: datetime
    execution_date: date
    instrument_id: str
    score: int
    reasons: list[str]
    risk_flags: list[str]
    reference_close: Decimal
    quantity: int


class TechnicalScreenAuditResponse(BaseModel):
    trade_date: date
    decision_asof: datetime
    observed_instruments: int
    eligible_instruments: int
    universe_instruments: int
    classification_coverage_pct: float | None
    selected_orders: int
    excluded_by_reason: dict[str, int]
    warnings: list[str]


class TechnicalMomentumBacktestResponse(BaseModel):
    strategy_name: str
    data_asof: datetime
    start_date: date
    end_date: date
    session_count: int
    screen_count: int
    selected_signal_count: int
    candidate_signal_count: int
    signals: list[TechnicalSignalResponse]
    candidate_signals: list[TechnicalSignalResponse]
    screens: list[TechnicalScreenAuditResponse]
    coverage: BacktestCoverageResponse
    metrics: BacktestMetricsResponse
    benchmark_comparison: BacktestBenchmarkResponse
    trades: list[BacktestTradeResponse]
    exit_attribution: list[BacktestExitAttributionResponse]
    equity_curve: list[BacktestEquityResponse]
    warnings: list[str]
    assumptions: list[str]


class CostSensitivityScenarioInput(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    commission_rate: Decimal | None = Field(default=None, ge=0)
    minimum_commission: Decimal | None = Field(default=None, ge=0)
    stamp_tax_rate: Decimal | None = Field(default=None, ge=0)
    transfer_fee_rate: Decimal | None = Field(default=None, ge=0)
    slippage_bps: Decimal | None = Field(default=None, ge=0)


class CostSensitivityBacktestRequest(TechnicalMomentumBacktestRequest):
    scenarios: list[CostSensitivityScenarioInput] = Field(min_length=1, max_length=5)


class CostSensitivityScenarioResponse(BaseModel):
    name: str
    commission_rate: Decimal
    minimum_commission: Decimal
    stamp_tax_rate: Decimal
    transfer_fee_rate: Decimal
    slippage_bps: Decimal
    metrics: BacktestMetricsResponse
    delta_total_return_pct: Decimal | None
    delta_total_fees: Decimal


class CostSensitivityBacktestResponse(BaseModel):
    data_asof: datetime
    start_date: date
    end_date: date
    baseline: CostSensitivityScenarioResponse
    scenarios: list[CostSensitivityScenarioResponse]
    assumptions: list[str]


class WalkForwardBacktestRequest(TechnicalMomentumBacktestRequest):
    train_sessions: int = Field(default=120, ge=60, le=250)
    test_sessions: int = Field(default=20, ge=1, le=250)
    step_sessions: int | None = Field(default=None, ge=1, le=250)
    expanding: bool = True


class WalkForwardFoldResponse(BaseModel):
    fold_number: int
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    session_count: int
    screen_count: int
    candidate_signal_count: int
    metrics: BacktestMetricsResponse
    benchmark_comparison: BacktestBenchmarkResponse
    exit_attribution: list[BacktestExitAttributionResponse]


class WalkForwardEquityPointResponse(BaseModel):
    trade_date: date
    fold_number: int
    equity_index: Decimal | None


class WalkForwardBacktestResponse(BaseModel):
    data_asof: datetime
    fold_count: int
    folds: list[WalkForwardFoldResponse]
    stitched_equity_curve: list[WalkForwardEquityPointResponse]
    stitched_total_return_pct: Decimal | None
    stitched_max_drawdown_pct: Decimal | None
    assumptions: list[str]


def _build_benchmark_comparison(
    connection,
    index_id: str,
    equity_curve: Sequence[DailyEquitySnapshot],
    *,
    asof: datetime,
    metrics_start_date: date | None = None,
    initial_equity: Decimal | None = None,
) -> BacktestBenchmarkResponse:
    snapshots = list(equity_curve)
    if not snapshots:
        return _benchmark_response(compare_to_benchmark([], {}, index_id=index_id))
    if metrics_start_date is None:
        baseline_date = snapshots[0].trade_date
    else:
        start = next(
            (i for i, item in enumerate(snapshots) if item.trade_date == metrics_start_date),
            None,
        )
        if start is None or start == 0:
            raise ValueError("benchmark OOS window requires a preceding baseline session")
        baseline_date = snapshots[start - 1].trade_date
    closes = load_benchmark_closes(
        connection,
        index_id,
        start_date=baseline_date,
        end_date=snapshots[-1].trade_date,
        asof=asof,
        include_previous=metrics_start_date is None and initial_equity is not None,
    )
    return _benchmark_response(
        compare_to_benchmark(
            snapshots,
            closes,
            index_id=index_id,
            metrics_start_date=metrics_start_date,
            initial_equity=initial_equity,
        )
    )


def build_backtests_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/backtests", tags=["backtests"])

    @router.post(
        "/technical-momentum",
        response_model=TechnicalMomentumBacktestResponse,
    )
    def run_technical_momentum(
        request: TechnicalMomentumBacktestRequest,
    ) -> TechnicalMomentumBacktestResponse:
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

        try:
            connection = open_api_database(settings)
        except (DatabaseBusyError, InsufficientDiskSpaceError):
            raise
        except (FileNotFoundError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            result = run_technical_momentum_backtest(
                connection,
                start_date=request.start_date,
                end_date=request.end_date,
                data_asof=request.data_asof,
                backtest_config=BacktestConfig(
                    initial_cash=request.initial_cash,
                    execution_costs=ExecutionCostConfig(
                        commission_rate=request.commission_rate,
                        minimum_commission=request.minimum_commission,
                        stamp_tax_rate=request.stamp_tax_rate,
                        transfer_fee_rate=request.transfer_fee_rate,
                        slippage_bps=request.slippage_bps,
                    ),
                ),
                strategy_config=TechnicalMomentumConfig(
                    max_positions=request.max_positions,
                    allocation_fraction=request.allocation_fraction,
                    cash_buffer_fraction=request.cash_buffer_fraction,
                    minimum_score=request.minimum_score,
                    signal_frequency_sessions=request.signal_frequency_sessions,
                    lookback_sessions=request.lookback_sessions,
                    screen_limit=request.screen_limit,
                    stop_loss_fraction=request.stop_loss_fraction,
                    trailing_stop_fraction=request.trailing_stop_fraction,
                    max_holding_sessions=request.max_holding_sessions,
                    trend_exit_sessions=request.trend_exit_sessions,
                    rebalance_every_screens=request.rebalance_every_screens,
                    lot_size=request.lot_size,
                    exchanges=tuple(request.exchanges),
                ),
            )
            benchmark_comparison = _build_benchmark_comparison(
                connection,
                request.benchmark_index_id,
                result.result.equity_curve,
                asof=request.data_asof,
                initial_equity=request.initial_cash,
            )
        except LookupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

        market_data = result.execution_data
        backtest = result.result
        coverage = BacktestCoverageResponse(
            requested_instruments=market_data.requested_instruments,
            master_available_instruments=market_data.master_available_instruments,
            missing_master_count=market_data.missing_master_count,
            ambiguous_master_count=market_data.ambiguous_master_count,
            missing_master_session_count=market_data.missing_master_session_count,
            ambiguous_master_session_count=market_data.ambiguous_master_session_count,
            not_yet_listed_count=market_data.not_yet_listed_count,
            delisted_count=market_data.delisted_count,
            inactive_status_count=market_data.inactive_status_count,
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
            order_count=backtest.metrics.order_count,
            filled_order_count=backtest.metrics.filled_order_count,
            unfilled_order_count=backtest.metrics.unfilled_order_count,
            rejected_order_count=backtest.metrics.rejected_order_count,
            fill_rate_pct=backtest.metrics.fill_rate_pct,
            total_fees=backtest.metrics.total_fees,
            final_equity=backtest.metrics.final_equity,
            total_return_pct=backtest.metrics.total_return_pct,
            max_drawdown_pct=backtest.metrics.max_drawdown_pct,
            annualized_return_pct=backtest.metrics.annualized_return_pct,
            annualized_volatility_pct=backtest.metrics.annualized_volatility_pct,
            sharpe_ratio=backtest.metrics.sharpe_ratio,
            calmar_ratio=backtest.metrics.calmar_ratio,
            stale_position_days=backtest.metrics.stale_position_days,
            unpriced_position_days=backtest.metrics.unpriced_position_days,
        )
        trades = [
            BacktestTradeResponse(
                signal_date=trade.signal_date,
                execution_date=trade.execution_date,
                instrument_id=trade.result.instrument_id,
                side=trade.result.side.value,
                status=trade.result.status.value,
                reason=trade.result.reason,
                signal_reason=trade.signal_reason,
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
            for trade in backtest.trades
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
            for snapshot in backtest.equity_curve
        ]
        return TechnicalMomentumBacktestResponse(
            strategy_name=result.strategy_name,
            data_asof=market_data.asof,
            start_date=request.start_date,
            end_date=request.end_date,
            session_count=len(market_data.sessions),
            screen_count=len(result.signal_schedule.audits),
            selected_signal_count=len(result.signal_schedule.decisions),
            candidate_signal_count=len(result.signal_schedule.entry_candidates),
            signals=[
                TechnicalSignalResponse(
                    signal_date=item.signal_date,
                    decision_asof=item.decision_asof,
                    execution_date=item.execution_date,
                    instrument_id=item.instrument_id,
                    score=item.score,
                    reasons=list(item.reasons),
                    risk_flags=list(item.risk_flags),
                    reference_close=item.reference_close,
                    quantity=item.quantity,
                )
                for item in result.signal_schedule.decisions
            ],
            candidate_signals=[
                TechnicalSignalResponse(
                    signal_date=item.signal_date,
                    decision_asof=item.decision_asof,
                    execution_date=item.execution_date,
                    instrument_id=item.instrument_id,
                    score=item.score,
                    reasons=list(item.reasons),
                    risk_flags=list(item.risk_flags),
                    reference_close=item.reference_close,
                    quantity=item.quantity,
                )
                for item in result.signal_schedule.entry_candidates
            ],
            screens=[
                TechnicalScreenAuditResponse(
                    trade_date=item.trade_date,
                    decision_asof=item.decision_asof,
                    observed_instruments=item.observed_instruments,
                    eligible_instruments=item.eligible_instruments,
                    universe_instruments=item.universe_instruments,
                    classification_coverage_pct=item.classification_coverage_pct,
                    selected_orders=item.selected_orders,
                    excluded_by_reason=item.excluded_by_reason,
                    warnings=list(item.warnings),
                )
                for item in result.signal_schedule.audits
            ],
            coverage=coverage,
            metrics=metrics,
            benchmark_comparison=benchmark_comparison,
            trades=trades,
            exit_attribution=[
                BacktestExitAttributionResponse(
                    signal_reason=item.signal_reason,
                    sell_order_count=item.sell_order_count,
                    filled_exit_count=item.filled_exit_count,
                    unfilled_exit_count=item.unfilled_exit_count,
                    rejected_exit_count=item.rejected_exit_count,
                    profitable_exit_count=item.profitable_exit_count,
                    losing_exit_count=item.losing_exit_count,
                    total_realized_pnl=item.total_realized_pnl,
                    total_exit_fees=item.total_exit_fees,
                    win_rate_pct=item.win_rate_pct,
                    average_realized_pnl=item.average_realized_pnl,
                )
                for item in backtest.exit_attribution
            ],
            equity_curve=equity_curve,
            warnings=list(market_data.warnings),
            assumptions=list(backtest.assumptions),
        )


    @router.post(
        "/technical-momentum/cost-sensitivity",
        response_model=CostSensitivityBacktestResponse,
    )
    def run_technical_momentum_cost_sensitivity(
        request: CostSensitivityBacktestRequest,
    ) -> CostSensitivityBacktestResponse:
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
        scenario_names = [item.name.strip().casefold() for item in request.scenarios]
        if any(not name for name in scenario_names) or len(set(scenario_names)) != len(
            scenario_names
        ):
            raise HTTPException(
                status_code=422,
                detail="Scenario names must be non-empty and unique.",
            )

        try:
            connection = open_api_database(settings)
        except (DatabaseBusyError, InsufficientDiskSpaceError):
            raise
        except (FileNotFoundError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            template = run_technical_momentum_backtest(
                connection,
                start_date=request.start_date,
                end_date=request.end_date,
                data_asof=request.data_asof,
                backtest_config=BacktestConfig(
                    initial_cash=request.initial_cash,
                    execution_costs=ExecutionCostConfig(
                        commission_rate=request.commission_rate,
                        minimum_commission=request.minimum_commission,
                        stamp_tax_rate=request.stamp_tax_rate,
                        transfer_fee_rate=request.transfer_fee_rate,
                        slippage_bps=request.slippage_bps,
                    ),
                ),
                strategy_config=TechnicalMomentumConfig(
                    max_positions=request.max_positions,
                    allocation_fraction=request.allocation_fraction,
                    cash_buffer_fraction=request.cash_buffer_fraction,
                    minimum_score=request.minimum_score,
                    signal_frequency_sessions=request.signal_frequency_sessions,
                    lookback_sessions=request.lookback_sessions,
                    screen_limit=request.screen_limit,
                    stop_loss_fraction=request.stop_loss_fraction,
                    trailing_stop_fraction=request.trailing_stop_fraction,
                    max_holding_sessions=request.max_holding_sessions,
                    trend_exit_sessions=request.trend_exit_sessions,
                    rebalance_every_screens=request.rebalance_every_screens,
                    lot_size=request.lot_size,
                    exchanges=tuple(request.exchanges),
                ),
            )
            baseline_metrics = template.result.metrics

            def scenario_response(name, costs, result):
                scenario_metrics = result.metrics
                return CostSensitivityScenarioResponse(
                    name=name,
                    commission_rate=costs.commission_rate,
                    minimum_commission=costs.minimum_commission,
                    stamp_tax_rate=costs.stamp_tax_rate,
                    transfer_fee_rate=costs.transfer_fee_rate,
                    slippage_bps=costs.slippage_bps,
                    metrics=_metrics_response(scenario_metrics),
                    delta_total_return_pct=(
                        scenario_metrics.total_return_pct - baseline_metrics.total_return_pct
                        if scenario_metrics.total_return_pct is not None
                        and baseline_metrics.total_return_pct is not None
                        else None
                    ),
                    delta_total_fees=scenario_metrics.total_fees - baseline_metrics.total_fees,
                )

            baseline_costs = ExecutionCostConfig(
                commission_rate=request.commission_rate,
                minimum_commission=request.minimum_commission,
                stamp_tax_rate=request.stamp_tax_rate,
                transfer_fee_rate=request.transfer_fee_rate,
                slippage_bps=request.slippage_bps,
            )
            baseline = scenario_response("base", baseline_costs, template.result)
            scenario_results = []
            for scenario in request.scenarios:
                costs = ExecutionCostConfig(
                    commission_rate=(
                        request.commission_rate
                        if scenario.commission_rate is None
                        else scenario.commission_rate
                    ),
                    minimum_commission=(
                        request.minimum_commission
                        if scenario.minimum_commission is None
                        else scenario.minimum_commission
                    ),
                    stamp_tax_rate=(
                        request.stamp_tax_rate
                        if scenario.stamp_tax_rate is None
                        else scenario.stamp_tax_rate
                    ),
                    transfer_fee_rate=(
                        request.transfer_fee_rate
                        if scenario.transfer_fee_rate is None
                        else scenario.transfer_fee_rate
                    ),
                    slippage_bps=(
                        request.slippage_bps
                        if scenario.slippage_bps is None
                        else scenario.slippage_bps
                    ),
                )
                replayed = replay_technical_momentum_execution(
                    template,
                    BacktestConfig(
                        initial_cash=request.initial_cash,
                        execution_costs=costs,
                    ),
                )
                scenario_results.append(
                    scenario_response(scenario.name.strip(), costs, replayed.result)
                )
        except LookupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

        return CostSensitivityBacktestResponse(
            data_asof=request.data_asof,
            start_date=request.start_date,
            end_date=request.end_date,
            baseline=baseline,
            scenarios=scenario_results,
            assumptions=[
                (
                    "All scenarios reuse the same point-in-time signal schedule, execution "
                    "bars, and risk-exit observations; only execution-cost assumptions change."
                ),
                (
                    "Each scenario is replayed independently from the same initial cash "
                    "and portfolio state."
                ),
                (
                    "Scenario deltas are measured against the base cost configuration; "
                    "delta_total_return_pct is in percentage points."
                ),
                (
                    "This is an execution-cost sensitivity analysis, not a parameter "
                    "optimization or a forecast."
                ),
            ],
        )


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
            connection = open_api_database(settings)
        except (DatabaseBusyError, InsufficientDiskSpaceError):
            raise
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
                        signal_reason=item.signal_reason,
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
            benchmark_comparison = _build_benchmark_comparison(
                connection,
                request.benchmark_index_id,
                result.equity_curve,
                asof=request.data_asof,
                initial_equity=request.initial_cash,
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
            missing_master_session_count=market_data.missing_master_session_count,
            ambiguous_master_session_count=market_data.ambiguous_master_session_count,
            not_yet_listed_count=market_data.not_yet_listed_count,
            delisted_count=market_data.delisted_count,
            inactive_status_count=market_data.inactive_status_count,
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
            annualized_return_pct=result.metrics.annualized_return_pct,
            annualized_volatility_pct=result.metrics.annualized_volatility_pct,
            sharpe_ratio=result.metrics.sharpe_ratio,
            calmar_ratio=result.metrics.calmar_ratio,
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
                signal_reason=trade.signal_reason,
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
            benchmark_comparison=benchmark_comparison,
            trades=trades,
            exit_attribution=[
                BacktestExitAttributionResponse(
                    signal_reason=item.signal_reason,
                    sell_order_count=item.sell_order_count,
                    filled_exit_count=item.filled_exit_count,
                    unfilled_exit_count=item.unfilled_exit_count,
                    rejected_exit_count=item.rejected_exit_count,
                    profitable_exit_count=item.profitable_exit_count,
                    losing_exit_count=item.losing_exit_count,
                    total_realized_pnl=item.total_realized_pnl,
                    total_exit_fees=item.total_exit_fees,
                    win_rate_pct=item.win_rate_pct,
                    average_realized_pnl=item.average_realized_pnl,
                )
                for item in result.exit_attribution
            ],
            equity_curve=equity_curve,
            warnings=list(market_data.warnings),
            assumptions=list(result.assumptions),
        )

    @router.post(
        "/technical-momentum/walk-forward",
        response_model=WalkForwardBacktestResponse,
    )
    def run_technical_momentum_walk_forward_api(
        request: WalkForwardBacktestRequest,
    ) -> WalkForwardBacktestResponse:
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
        try:
            connection = open_api_database(settings)
        except (DatabaseBusyError, InsufficientDiskSpaceError):
            raise
        except (FileNotFoundError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            evaluation = run_technical_momentum_walk_forward(
                connection,
                start_date=request.start_date,
                end_date=request.end_date,
                data_asof=request.data_asof,
                backtest_config=BacktestConfig(
                    initial_cash=request.initial_cash,
                    execution_costs=ExecutionCostConfig(
                        commission_rate=request.commission_rate,
                        minimum_commission=request.minimum_commission,
                        stamp_tax_rate=request.stamp_tax_rate,
                        transfer_fee_rate=request.transfer_fee_rate,
                        slippage_bps=request.slippage_bps,
                    ),
                ),
                strategy_config=TechnicalMomentumConfig(
                    max_positions=request.max_positions,
                    allocation_fraction=request.allocation_fraction,
                    cash_buffer_fraction=request.cash_buffer_fraction,
                    minimum_score=request.minimum_score,
                    signal_frequency_sessions=request.signal_frequency_sessions,
                    lookback_sessions=request.lookback_sessions,
                    screen_limit=request.screen_limit,
                    stop_loss_fraction=request.stop_loss_fraction,
                    trailing_stop_fraction=request.trailing_stop_fraction,
                    max_holding_sessions=request.max_holding_sessions,
                    trend_exit_sessions=request.trend_exit_sessions,
                    rebalance_every_screens=request.rebalance_every_screens,
                    lot_size=request.lot_size,
                    exchanges=tuple(request.exchanges),
                ),
                train_sessions=request.train_sessions,
                test_sessions=request.test_sessions,
                step_sessions=request.step_sessions,
                expanding=request.expanding,
            )
            benchmark_comparisons = {
                item.fold.fold_number: _build_benchmark_comparison(
                    connection,
                    request.benchmark_index_id,
                    item.strategy_result.result.equity_curve,
                    asof=request.data_asof,
                    metrics_start_date=item.fold.test_start,
                )
                for item in evaluation.folds
            }
        except LookupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

        fold_responses = []
        for item in evaluation.folds:
            metrics = item.strategy_result.result.metrics
            fold_responses.append(
                WalkForwardFoldResponse(
                    fold_number=item.fold.fold_number,
                    train_start=item.fold.train_start,
                    train_end=item.fold.train_end,
                    test_start=item.fold.test_start,
                    test_end=item.fold.test_end,
                    session_count=len(item.strategy_result.execution_data.sessions),
                    screen_count=len(item.strategy_result.signal_schedule.audits),
                    candidate_signal_count=len(
                        item.strategy_result.signal_schedule.entry_candidates
                    ),
                    benchmark_comparison=benchmark_comparisons[item.fold.fold_number],
                    exit_attribution=[
                        BacktestExitAttributionResponse(
                            signal_reason=attribution.signal_reason,
                            sell_order_count=attribution.sell_order_count,
                            filled_exit_count=attribution.filled_exit_count,
                            unfilled_exit_count=attribution.unfilled_exit_count,
                            rejected_exit_count=attribution.rejected_exit_count,
                            profitable_exit_count=attribution.profitable_exit_count,
                            losing_exit_count=attribution.losing_exit_count,
                            total_realized_pnl=attribution.total_realized_pnl,
                            total_exit_fees=attribution.total_exit_fees,
                            win_rate_pct=attribution.win_rate_pct,
                            average_realized_pnl=attribution.average_realized_pnl,
                        )
                        for attribution in item.strategy_result.result.exit_attribution
                    ],
                    metrics=BacktestMetricsResponse(
                        order_count=metrics.order_count,
                        filled_order_count=metrics.filled_order_count,
                        unfilled_order_count=metrics.unfilled_order_count,
                        rejected_order_count=metrics.rejected_order_count,
                        fill_rate_pct=metrics.fill_rate_pct,
                        total_fees=metrics.total_fees,
                        final_equity=metrics.final_equity,
                        total_return_pct=metrics.total_return_pct,
                        max_drawdown_pct=metrics.max_drawdown_pct,
                        annualized_return_pct=metrics.annualized_return_pct,
                        annualized_volatility_pct=metrics.annualized_volatility_pct,
                        sharpe_ratio=metrics.sharpe_ratio,
                        calmar_ratio=metrics.calmar_ratio,
                        stale_position_days=metrics.stale_position_days,
                        unpriced_position_days=metrics.unpriced_position_days,
                    ),
                )
            )
        return WalkForwardBacktestResponse(
            data_asof=request.data_asof,
            fold_count=len(evaluation.folds),
            folds=fold_responses,
            stitched_equity_curve=[
                WalkForwardEquityPointResponse(
                    trade_date=point.trade_date,
                    fold_number=point.fold_number,
                    equity_index=point.equity_index,
                )
                for point in evaluation.stitched_equity_curve
            ],
            stitched_total_return_pct=evaluation.stitched_total_return_pct,
            stitched_max_drawdown_pct=evaluation.stitched_max_drawdown_pct,
            assumptions=list(evaluation.assumptions),
        )


    return router
