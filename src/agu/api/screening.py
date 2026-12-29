"""Market screening and technical scanner endpoints."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query

from agu.api.schemas_market import (
    MarketScanCandidateResponse,
    MarketScanRequestPayload,
    MarketScanResponse,
    TechnicalCandidateResponse,
    TechnicalScreenResponse,
)
from agu.config import Settings
from agu.market_scanner import MarketScanRequest, run_market_scan
from agu.storage import open_api_database
from agu.technical_screen import calculate_technical_screen


def build_screening_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/market-data", tags=["market-data"])

    @router.post("/screening/scan", response_model=MarketScanResponse)
    def market_scan(payload: MarketScanRequestPayload) -> MarketScanResponse:
        if payload.asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            try:
                result = run_market_scan(
                    connection,
                    MarketScanRequest(
                        trade_date=payload.trade_date,
                        asof=payload.asof,
                        source=payload.source,
                        lookback_sessions=payload.lookback_sessions,
                        benchmark_index_id=payload.benchmark_index_id,
                        preset=payload.preset,
                        exchanges=(
                            None if payload.exchanges is None else tuple(payload.exchanges)
                        ),
                        min_close=payload.min_close,
                        max_close=payload.max_close,
                        min_change_pct=payload.min_change_pct,
                        max_change_pct=payload.max_change_pct,
                        min_return_5d_pct=payload.min_return_5d_pct,
                        max_return_5d_pct=payload.max_return_5d_pct,
                        min_return_20d_pct=payload.min_return_20d_pct,
                        max_return_20d_pct=payload.max_return_20d_pct,
                        min_rsi14=payload.min_rsi14,
                        max_rsi14=payload.max_rsi14,
                        min_volume_ratio_20=payload.min_volume_ratio_20,
                        max_volume_ratio_20=payload.max_volume_ratio_20,
                        min_atr14_pct=payload.min_atr14_pct,
                        max_atr14_pct=payload.max_atr14_pct,
                        min_rs_20d_pct=payload.min_rs_20d_pct,
                        min_avg_turnover_20=payload.min_avg_turnover_20,
                        required_signals=tuple(payload.required_signals),
                        any_signals=tuple(payload.any_signals),
                        exclude_st=payload.exclude_st,
                        min_bars=payload.min_bars,
                        sort_by=payload.sort_by,
                        limit=payload.limit,
                    ),
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return MarketScanResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                preset=result.preset,
                benchmark_index_id=result.benchmark_index_id,
                total_scanned=result.total_scanned,
                eligible_count=result.eligible_count,
                matched_count=result.matched_count,
                excluded_st_count=result.excluded_st_count,
                insufficient_history_count=result.insufficient_history_count,
                ambiguous_keys=result.ambiguous_keys,
                items=[
                    MarketScanCandidateResponse(
                        instrument_id=item.instrument_id,
                        name=item.name,
                        exchange=item.exchange,
                        trade_date=item.trade_date,
                        close=item.close,
                        change_pct=item.change_pct,
                        observed_bars=item.observed_bars,
                        return_5d_pct=item.return_5d_pct,
                        return_20d_pct=item.return_20d_pct,
                        rs_20d_pct=item.rs_20d_pct,
                        ma20=item.ma20,
                        ma60=item.ma60,
                        rsi14=item.rsi14,
                        macd_dif=item.macd_dif,
                        kdj_k=item.kdj_k,
                        volume_ratio_20=item.volume_ratio_20,
                        atr14_pct=item.atr14_pct,
                        avg_turnover_20=item.avg_turnover_20,
                        score=item.score,
                        signals=list(item.signals),
                        signal_codes=list(item.signal_codes),
                        risk_flags=list(item.risk_flags),
                    )
                    for item in result.items
                ],
                warnings=list(result.warnings),
                disclaimer=result.disclaimer,
            )
        finally:
            connection.close()

    @router.get("/screening/technical", response_model=TechnicalScreenResponse)
    def technical_screen(
        trade_date: date,
        asof: datetime,
        limit: int = Query(default=50, ge=1, le=200),
        lookback_sessions: int = Query(default=120, ge=60, le=250),
        allow_late_snapshot: bool = Query(default=False),
    ) -> TechnicalScreenResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            try:
                result = calculate_technical_screen(
                    connection,
                    trade_date,
                    asof=asof,
                    limit=limit,
                    lookback_sessions=lookback_sessions,
                    allow_late_snapshot=allow_late_snapshot,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return TechnicalScreenResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                observed_instruments=result.observed_instruments,
                eligible_instruments=result.eligible_instruments,
                excluded_instruments=result.excluded_instruments,
                lookback_sessions=result.lookback_sessions,
                universe_instruments=result.universe_instruments,
                universe_classification_coverage_pct=(
                    result.universe_classification_coverage_pct
                ),
                universe_data_warnings=list(result.universe_data_warnings),
                universe_basis=(
                    "event-date point-in-time instrument, classification, calendar, and "
                    "daily-bar snapshots constrained by source_asof and ingested_at"
                ),
                items=[
                    TechnicalCandidateResponse(
                        instrument_id=item.instrument_id,
                        name=item.name,
                        exchange=item.exchange,
                        board=item.board,
                        security_status=item.security_status,
                        trade_date=item.trade_date,
                        close=item.close,
                        history_bars=item.history_bars,
                        quality_status=item.quality_status,
                        return_5d_pct=item.return_5d_pct,
                        return_20d_pct=item.return_20d_pct,
                        sma20=item.sma20,
                        sma60=item.sma60,
                        rsi14=item.rsi14,
                        relative_volume20=item.relative_volume20,
                        atr14_pct=item.atr14_pct,
                        score=item.score,
                        reasons=list(item.reasons),
                        risk_flags=list(item.risk_flags),
                    )
                    for item in result.items
                ],
            )
        finally:
            connection.close()




    return router
