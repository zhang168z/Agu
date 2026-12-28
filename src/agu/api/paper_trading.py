"""Local simulated paper-trading and risk-control API router."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from agu.config import Settings
from agu.paper_trading import (
    PaperAccount,
    PaperOrder,
    calculate_position_size,
    create_paper_account,
    get_paper_account_summary,
    list_paper_accounts,
    list_paper_orders,
    submit_paper_order,
)
from agu.storage import API_WRITE_LOCK, open_api_database


class CreatePaperAccountRequest(BaseModel):
    name: str
    initial_cash: Decimal = Decimal("1000000")
    max_single_position_pct: Decimal = Decimal("0.25")
    max_total_exposure_pct: Decimal = Decimal("0.90")


class SubmitPaperOrderRequest(BaseModel):
    trade_date: date
    instrument_id: str
    side: str
    quantity: int
    price: Decimal
    strategy_ref: str | None = None
    notes: str | None = None


class PaperAccountResponse(BaseModel):
    account_id: str
    name: str
    initial_cash: Decimal
    cash: Decimal
    realized_pnl_total: Decimal
    total_fees_paid: Decimal
    max_single_position_pct: Decimal
    max_total_exposure_pct: Decimal
    created_at: datetime
    updated_at: datetime


class PaperPositionResponse(BaseModel):
    instrument_id: str
    quantity: int
    avg_cost: Decimal
    market_price: Decimal
    price_source: str
    market_value: Decimal
    unrealized_pnl: Decimal
    unrealized_pnl_pct: Decimal | None
    weight_pct: Decimal | None
    last_buy_date: date | None


class PaperAccountSummaryResponse(BaseModel):
    account: PaperAccountResponse
    market_value: Decimal
    total_equity: Decimal
    total_return_pct: Decimal | None
    exposure_pct: Decimal | None
    filled_orders: int
    rejected_orders: int
    positions: list[PaperPositionResponse]
    warnings: list[str]


class PositionSizeRequest(BaseModel):
    instrument_id: str
    total_equity: Decimal
    risk_pct: Decimal = Decimal("0.01")
    entry_price: Decimal
    stop_loss_price: Decimal
    target_price: Decimal | None = None
    max_single_position_pct: Decimal = Decimal("0.25")


class PositionSizeResponse(BaseModel):
    instrument_id: str
    is_star_market: bool
    total_equity: Decimal
    risk_pct: Decimal
    risk_budget: Decimal
    entry_price: Decimal
    stop_loss_price: Decimal
    stop_distance: Decimal
    target_price: Decimal | None
    reward_risk_ratio: Decimal | None
    recommended_shares: int
    position_notional: Decimal
    position_weight_pct: Decimal
    estimated_max_loss: Decimal
    capped_by_position_limit: bool
    warnings: list[str]


class PaperOrderResponse(BaseModel):
    order_id: str
    account_id: str
    trade_date: date
    instrument_id: str
    side: str
    quantity: int
    price: Decimal
    status: str
    reason: str | None
    gross_notional: Decimal
    commission: Decimal
    stamp_tax: Decimal
    transfer_fee: Decimal
    total_fees: Decimal
    realized_pnl: Decimal | None
    strategy_ref: str | None
    notes: str | None
    created_at: datetime


def _acc_resp(acc: PaperAccount) -> PaperAccountResponse:
    return PaperAccountResponse(
        account_id=acc.account_id,
        name=acc.name,
        initial_cash=acc.initial_cash,
        cash=acc.cash,
        realized_pnl_total=acc.realized_pnl_total,
        total_fees_paid=acc.total_fees_paid,
        max_single_position_pct=acc.max_single_position_pct,
        max_total_exposure_pct=acc.max_total_exposure_pct,
        created_at=acc.created_at,
        updated_at=acc.updated_at,
    )


def _ord_resp(order: PaperOrder) -> PaperOrderResponse:
    return PaperOrderResponse(
        order_id=order.order_id,
        account_id=order.account_id,
        trade_date=order.trade_date,
        instrument_id=order.instrument_id,
        side=order.side,
        quantity=order.quantity,
        price=order.price,
        status=order.status,
        reason=order.reason,
        gross_notional=order.gross_notional,
        commission=order.commission,
        stamp_tax=order.stamp_tax,
        transfer_fee=order.transfer_fee,
        total_fees=order.total_fees,
        realized_pnl=order.realized_pnl,
        strategy_ref=order.strategy_ref,
        notes=order.notes,
        created_at=order.created_at,
    )


def build_paper_trading_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/paper-trading", tags=["paper-trading"])

    def _open_db(*, read_only: bool):
        del read_only
        if not (settings.data_dir / "agu.duckdb").is_file():
            raise HTTPException(status_code=409, detail="Storage is not initialized.")
        connection = open_api_database(settings)
        has_table = connection.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = 'main' AND table_name = 'paper_accounts'
            """
        ).fetchone()[0]
        if not has_table:
            connection.close()
            raise HTTPException(
                status_code=409,
                detail="Paper trading requires schema version 17.",
            )
        return connection

    @router.post("/accounts", response_model=PaperAccountResponse)
    def create_account(request: CreatePaperAccountRequest) -> PaperAccountResponse:
        with API_WRITE_LOCK:
            connection = _open_db(read_only=False)
            try:
                try:
                    acc = create_paper_account(
                        connection,
                        name=request.name,
                        initial_cash=request.initial_cash,
                        max_single_position_pct=request.max_single_position_pct,
                        max_total_exposure_pct=request.max_total_exposure_pct,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                return _acc_resp(acc)
            finally:
                connection.close()

    @router.get("/accounts", response_model=list[PaperAccountResponse])
    def list_accounts() -> list[PaperAccountResponse]:
        connection = _open_db(read_only=True)
        try:
            return [_acc_resp(acc) for acc in list_paper_accounts(connection)]
        finally:
            connection.close()

    @router.get("/accounts/{account_id}", response_model=PaperAccountSummaryResponse)
    def account_summary(account_id: str) -> PaperAccountSummaryResponse:
        connection = _open_db(read_only=True)
        try:
            try:
                summary = get_paper_account_summary(connection, account_id)
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return PaperAccountSummaryResponse(
                account=_acc_resp(summary.account),
                market_value=summary.market_value,
                total_equity=summary.total_equity,
                total_return_pct=summary.total_return_pct,
                exposure_pct=summary.exposure_pct,
                filled_orders=summary.filled_orders,
                rejected_orders=summary.rejected_orders,
                positions=[
                    PaperPositionResponse(
                        instrument_id=p.instrument_id,
                        quantity=p.quantity,
                        avg_cost=p.avg_cost,
                        market_price=p.market_price,
                        price_source=p.price_source,
                        market_value=p.market_value,
                        unrealized_pnl=p.unrealized_pnl,
                        unrealized_pnl_pct=p.unrealized_pnl_pct,
                        weight_pct=p.weight_pct,
                        last_buy_date=p.last_buy_date,
                    )
                    for p in summary.positions
                ],
                warnings=list(summary.warnings),
            )
        finally:
            connection.close()

    @router.post("/accounts/{account_id}/orders", response_model=PaperOrderResponse)
    def submit_order(
        account_id: str, request: SubmitPaperOrderRequest
    ) -> PaperOrderResponse:
        with API_WRITE_LOCK:
            connection = _open_db(read_only=False)
            try:
                try:
                    order = submit_paper_order(
                        connection,
                        account_id=account_id,
                        trade_date=request.trade_date,
                        instrument_id=request.instrument_id,
                        side=request.side,
                        quantity=request.quantity,
                        price=request.price,
                        strategy_ref=request.strategy_ref,
                        notes=request.notes,
                    )
                except LookupError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                return _ord_resp(order)
            finally:
                connection.close()

    @router.post("/position-size", response_model=PositionSizeResponse)
    def position_size(request: PositionSizeRequest) -> PositionSizeResponse:
        try:
            plan = calculate_position_size(
                instrument_id=request.instrument_id,
                total_equity=request.total_equity,
                risk_pct=request.risk_pct,
                entry_price=request.entry_price,
                stop_loss_price=request.stop_loss_price,
                target_price=request.target_price,
                max_single_position_pct=request.max_single_position_pct,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return PositionSizeResponse(
            instrument_id=plan.instrument_id,
            is_star_market=plan.is_star_market,
            total_equity=plan.total_equity,
            risk_pct=plan.risk_pct,
            risk_budget=plan.risk_budget,
            entry_price=plan.entry_price,
            stop_loss_price=plan.stop_loss_price,
            stop_distance=plan.stop_distance,
            target_price=plan.target_price,
            reward_risk_ratio=plan.reward_risk_ratio,
            recommended_shares=plan.recommended_shares,
            position_notional=plan.position_notional,
            position_weight_pct=plan.position_weight_pct,
            estimated_max_loss=plan.estimated_max_loss,
            capped_by_position_limit=plan.capped_by_position_limit,
            warnings=list(plan.warnings),
        )

    @router.get("/accounts/{account_id}/orders", response_model=list[PaperOrderResponse])
    def list_orders(
        account_id: str, limit: int = Query(default=100, ge=1, le=500)
    ) -> list[PaperOrderResponse]:
        connection = _open_db(read_only=True)
        try:
            return [
                _ord_resp(item)
                for item in list_paper_orders(connection, account_id, limit=limit)
            ]
        finally:
            connection.close()

    return router
