"""Single-stock technical, fundamental, bar, and adjustment factor endpoints."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from agu.adjustments import load_adjustment_factor_history
from agu.api.schemas_market import (
    AdjustmentFactorHistoryResponse,
    AdjustmentFactorItem,
    AmbiguousBarKeyItem,
    DailyBarCoverageResponse,
    DailyBarHistoryResponse,
    DailyBarItem,
    DailyBarsResponse,
    FinancialReportHistoryResponse,
    FinancialReportItem,
    FundamentalSnapshotResponse,
    PriceLevelResponse,
    RelativeStrengthResponse,
    TechnicalAnalysisResponse,
    TechnicalIndicatorPointResponse,
    TechnicalSignalResponse,
)
from agu.config import Settings
from agu.daily_bar_history import query_daily_bars_asof
from agu.financial_reports import query_financial_reports_asof
from agu.fundamental_analysis import build_fundamental_snapshot
from agu.quality import daily_bar_coverage_report
from agu.storage import open_api_database
from agu.technical_analysis import calculate_technical_analysis


def build_stock_analysis_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/market-data", tags=["market-data"])

    @router.get("/technical/analysis", response_model=TechnicalAnalysisResponse)
    def technical_analysis(
        instrument_id: Annotated[str, Query(min_length=1, max_length=40)],
        trade_date: date,
        asof: datetime,
        lookback_sessions: int = Query(default=120, ge=20, le=250),
        benchmark_index_id: str | None = Query(default="000300.SH"),
        source: str | None = None,
    ) -> TechnicalAnalysisResponse:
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
                result = calculate_technical_analysis(
                    connection,
                    instrument_id,
                    trade_date,
                    asof=asof,
                    lookback_sessions=lookback_sessions,
                    benchmark_index_id=benchmark_index_id,
                    source=source,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            def _point_model(point) -> TechnicalIndicatorPointResponse:
                return TechnicalIndicatorPointResponse(
                    trade_date=point.trade_date,
                    open=point.open,
                    high=point.high,
                    low=point.low,
                    close=point.close,
                    volume=point.volume,
                    turnover=point.turnover,
                    change_pct=point.change_pct,
                    ma5=point.ma5,
                    ma10=point.ma10,
                    ma20=point.ma20,
                    ma60=point.ma60,
                    macd_dif=point.macd_dif,
                    macd_dea=point.macd_dea,
                    macd_hist=point.macd_hist,
                    rsi14=point.rsi14,
                    kdj_k=point.kdj_k,
                    kdj_d=point.kdj_d,
                    kdj_j=point.kdj_j,
                    boll_upper=point.boll_upper,
                    boll_mid=point.boll_mid,
                    boll_lower=point.boll_lower,
                    boll_bandwidth_pct=point.boll_bandwidth_pct,
                    atr14=point.atr14,
                    atr14_pct=point.atr14_pct,
                    vol_ma5=point.vol_ma5,
                    vol_ma20=point.vol_ma20,
                    volume_ratio_20=point.volume_ratio_20,
                )

            rs = result.relative_strength
            return TechnicalAnalysisResponse(
                instrument_id=result.instrument_id,
                instrument_name=result.instrument_name,
                exchange=result.exchange,
                source=result.source,
                requested_trade_date=result.requested_trade_date,
                latest_trade_date=result.latest_trade_date,
                asof=result.asof,
                lookback_sessions=result.lookback_sessions,
                observed_bars=result.observed_bars,
                ambiguous_keys=result.ambiguous_keys,
                data_quality=result.data_quality,
                latest=None if result.latest is None else _point_model(result.latest),
                return_5d_pct=result.return_5d_pct,
                return_20d_pct=result.return_20d_pct,
                return_60d_pct=result.return_60d_pct,
                relative_strength=RelativeStrengthResponse(
                    benchmark_index_id=rs.benchmark_index_id,
                    available=rs.available,
                    aligned_sessions=rs.aligned_sessions,
                    rs_5d_pct=rs.rs_5d_pct,
                    rs_20d_pct=rs.rs_20d_pct,
                    rs_60d_pct=rs.rs_60d_pct,
                    unavailable_reason=rs.unavailable_reason,
                ),
                signals=[
                    TechnicalSignalResponse(
                        code=item.code,
                        name=item.name,
                        category=item.category,
                        direction=item.direction,
                        evidence=dict(item.evidence),
                    )
                    for item in result.signals
                ],
                support_levels=[
                    PriceLevelResponse(
                        kind=item.kind,
                        price=item.price,
                        distance_pct=item.distance_pct,
                        basis=item.basis,
                        reference_date=item.reference_date,
                    )
                    for item in result.support_levels
                ],
                resistance_levels=[
                    PriceLevelResponse(
                        kind=item.kind,
                        price=item.price,
                        distance_pct=item.distance_pct,
                        basis=item.basis,
                        reference_date=item.reference_date,
                    )
                    for item in result.resistance_levels
                ],
                series=[_point_model(point) for point in result.series],
                warnings=list(result.warnings),
                disclaimer=result.disclaimer,
            )
        finally:
            connection.close()

    @router.get(
        "/fundamentals/analysis/asof",
        response_model=FundamentalSnapshotResponse,
    )
    def fundamental_analysis_asof(
        instrument_id: str,
        asof: datetime,
        source: str | None = None,
    ) -> FundamentalSnapshotResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        clean_instrument_id = instrument_id.strip().upper()
        if not clean_instrument_id:
            raise HTTPException(
                status_code=422,
                detail="instrument_id cannot be empty",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            has_reports = connection.execute(
                """
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema='main' AND table_name='financial_report_versions'
                """
            ).fetchone()[0]
            if not has_reports:
                raise HTTPException(
                    status_code=409,
                    detail="Financial report history is unavailable. Initialize schema version 9.",
                )
            resolved_source = (source or "").strip()
            if not resolved_source:
                cutoff = asof.astimezone(UTC).replace(tzinfo=None)
                sources = [
                    str(row[0])
                    for row in connection.execute(
                        """
                        SELECT DISTINCT source FROM financial_report_versions
                        WHERE instrument_id = ?
                          AND announcement_at <= ?
                          AND source_asof <= ? AND ingested_at <= ?
                        ORDER BY source
                        """,
                        [clean_instrument_id, cutoff, cutoff, cutoff],
                    ).fetchall()
                ]
                if not sources:
                    sources = [
                        str(row[0])
                        for row in connection.execute(
                            """
                            SELECT DISTINCT source FROM financial_report_versions
                            WHERE announcement_at <= ?
                              AND source_asof <= ? AND ingested_at <= ?
                            ORDER BY source
                            """,
                            [cutoff, cutoff, cutoff],
                        ).fetchall()
                    ]
                if len(sources) > 1:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            f"Multiple financial sources available ({', '.join(sources)}); "
                            "please specify source."
                        ),
                    )
                resolved_source = sources[0] if sources else ""
            try:
                if resolved_source:
                    history = query_financial_reports_asof(
                        connection,
                        source=resolved_source,
                        asof=asof,
                        instrument_id=clean_instrument_id,
                        limit=2_000,
                    )
                    reports = list(history.items)
                    ambiguous_keys = history.ambiguous_keys
                else:
                    reports = []
                    ambiguous_keys = 0
                result = build_fundamental_snapshot(
                    reports,
                    instrument_id=clean_instrument_id,
                    source=resolved_source or "unknown",
                    asof=asof,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return FundamentalSnapshotResponse(
                instrument_id=result.instrument_id,
                source=result.source,
                asof=result.asof,
                report_count=result.report_count,
                ambiguous_keys=ambiguous_keys,
                latest_income_period=result.latest_income_period,
                report_age_days=result.report_age_days,
                data_quality=result.data_quality,
                quality_profile=result.quality_profile,
                quality_flags=list(result.quality_flags),
                revenue_ttm=result.revenue_ttm,
                revenue_yoy_pct=result.revenue_yoy_pct,
                parent_net_profit_ttm=result.parent_net_profit_ttm,
                parent_net_profit_yoy_pct=result.parent_net_profit_yoy_pct,
                operating_cash_flow_ttm=result.operating_cash_flow_ttm,
                cashflow_to_profit_ratio=result.cashflow_to_profit_ratio,
                total_assets=result.total_assets,
                total_liabilities=result.total_liabilities,
                parent_equity=result.parent_equity,
                debt_to_asset_pct=result.debt_to_asset_pct,
                roe_pct=result.roe_pct,
                gross_margin_pct=result.gross_margin_pct,
                net_margin_pct=result.net_margin_pct,
                warnings=(
                    list(result.warnings)
                    + (
                        ["ambiguous_latest_financial_versions_excluded"]
                        if ambiguous_keys
                        else []
                    )
                ),
            )
        finally:
            connection.close()

    @router.get(
        "/fundamentals/reports/asof",
        response_model=FinancialReportHistoryResponse,
    )
    def query_financial_reports_asof_api(
        source: str,
        asof: datetime,
        instrument_id: str | None = None,
        statement_type: str | None = None,
        start_period: date | None = None,
        end_period: date | None = None,
        limit: int = Query(default=500, ge=1, le=2_000),
    ) -> FinancialReportHistoryResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        if start_period is not None and end_period is not None and start_period > end_period:
            raise HTTPException(
                status_code=422,
                detail="start_period must not be after end_period",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            has_reports = connection.execute(
                """
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema='main' AND table_name='financial_report_versions'
                """
            ).fetchone()[0]
            if not has_reports:
                raise HTTPException(
                    status_code=409,
                    detail="Financial report history is unavailable. Initialize schema version 9.",
                )
            try:
                result = query_financial_reports_asof(
                    connection,
                    source=source,
                    asof=asof,
                    instrument_id=instrument_id,
                    statement_type=statement_type,
                    start_period=start_period,
                    end_period=end_period,
                    limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            items = [
                FinancialReportItem(
                    instrument_id=item.instrument_id,
                    statement_type=item.statement_type,
                    period_end=item.period_end,
                    period_basis=item.period_basis,
                    announcement_at=item.announcement_at,
                    currency=item.currency,
                    metrics=item.metrics,
                    source=item.source,
                    source_asof=item.source_asof,
                )
                for item in result.items
            ]
            return FinancialReportHistoryResponse(
                source=result.source,
                asof=result.asof,
                count=len(items),
                ambiguous_keys=result.ambiguous_keys,
                history_basis=(
                    "append-only financial_report_versions; source, announcement, "
                    "and provider-availability cutoffs"
                ),
                items=items,
            )
        finally:
            connection.close()

    @router.get(
        "/adjustment-factors/asof",
        response_model=AdjustmentFactorHistoryResponse,
    )
    def query_adjustment_factors_asof_api(
        source: str,
        asof: datetime,
        instrument_ids: Annotated[list[str], Query(min_length=1, max_length=1_000)],
        start_date: date = ...,
        end_date: date = ...,
    ) -> AdjustmentFactorHistoryResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        if start_date > end_date:
            raise HTTPException(
                status_code=422,
                detail="start_date must not be after end_date",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            has_versions = connection.execute(
                """
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema='main' AND table_name='adjustment_factor_versions'
                """
            ).fetchone()[0]
            if not has_versions:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Adjustment-factor history is unavailable. "
                        "Initialize schema version 15."
                    ),
                )
            try:
                factors = load_adjustment_factor_history(
                    connection,
                    instrument_ids,
                    start_date=start_date,
                    end_date=end_date,
                    source=source,
                    asof=asof,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return AdjustmentFactorHistoryResponse(
                source=source.strip(),
                asof=asof,
                count=len(factors),
                history_basis=(
                    "append-only adjustment_factor_versions; provider-scoped "
                    "source_asof and ingested_at cutoffs"
                ),
                items=[
                    AdjustmentFactorItem(
                        instrument_id=item.instrument_id,
                        trade_date=item.trade_date,
                        adj_factor=item.adj_factor,
                        source=item.source,
                        source_asof=item.source_asof,
                        ingested_at=item.ingested_at,
                        payload_hash=item.payload_hash,
                    )
                    for item in factors
                ],
            )
        finally:
            connection.close()

    @router.get("/daily-bars/asof", response_model=DailyBarHistoryResponse)
    def query_daily_bars_asof_api(
        source: str,
        asof: datetime,
        start_date: date | None = None,
        end_date: date | None = None,
        instrument_id: str | None = None,
        limit: int = Query(default=2_000, ge=1, le=2_000),
    ) -> DailyBarHistoryResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        if start_date is not None and end_date is not None and start_date > end_date:
            raise HTTPException(
                status_code=422,
                detail="start_date must not be after end_date",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            has_versions = connection.execute(
                """
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema='main' AND table_name='daily_bar_versions'
                """
            ).fetchone()[0]
            if not has_versions:
                raise HTTPException(
                    status_code=409,
                    detail="Daily-bar version history is unavailable. Initialize schema version 8.",
                )
            try:
                result = query_daily_bars_asof(
                    connection,
                    source=source,
                    asof=asof,
                    start_date=start_date,
                    end_date=end_date,
                    instrument_id=instrument_id,
                    limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            items = [
                DailyBarItem(
                    instrument_id=item.instrument_id,
                    trade_date=item.trade_date,
                    open=item.open,
                    high=item.high,
                    low=item.low,
                    close=item.close,
                    volume=item.volume,
                    turnover=item.turnover,
                    source=item.source,
                    source_asof=item.source_asof,
                )
                for item in result.items
            ]
            return DailyBarHistoryResponse(
                source=result.source,
                asof=result.asof,
                count=len(items),
                ambiguous_keys=result.ambiguous_keys,
                history_basis=(
                    "append-only daily_bar_versions; explicit source/asof cutoff; "
                    "no pre-migration backfill"
                ),
                items=items,
            )
        finally:
            connection.close()

    @router.get("/daily-bars", response_model=DailyBarsResponse)
    def query_daily_bars(
        instrument_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = Query(default=500, ge=1, le=5_000),
    ) -> DailyBarsResponse:
        if start_date is not None and end_date is not None and start_date > end_date:
            raise HTTPException(status_code=422, detail="start_date must not be after end_date")
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            sql = """
                SELECT instrument_id, trade_date, open, high, low, close, volume,
                       turnover, source, source_asof
                FROM daily_bars
                WHERE instrument_id = ?
            """
            params: list[object] = [instrument_id]
            if start_date is not None:
                sql += " AND trade_date >= ?"
                params.append(start_date)
            if end_date is not None:
                sql += " AND trade_date <= ?"
                params.append(end_date)
            sql += " ORDER BY trade_date DESC LIMIT ?"
            params.append(limit)
            rows = connection.execute(sql, params).fetchall()
            items = [
                DailyBarItem(
                    instrument_id=row[0],
                    trade_date=row[1],
                    open=row[2],
                    high=row[3],
                    low=row[4],
                    close=row[5],
                    volume=row[6],
                    turnover=row[7],
                    source=row[8],
                    source_asof=row[9],
                )
                for row in rows
            ]
            return DailyBarsResponse(items=items, count=len(items), limit=limit)
        finally:
            connection.close()

    @router.get("/daily-bars/coverage", response_model=DailyBarCoverageResponse)
    def daily_bars_coverage(
        source: Annotated[str, Query(min_length=1, max_length=100)],
        start_date: date,
        end_date: date,
        asof: datetime | None = None,
    ) -> DailyBarCoverageResponse:
        if asof is not None and asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        if start_date > end_date:
            raise HTTPException(
                status_code=422,
                detail="start_date must not be after end_date",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            report = daily_bar_coverage_report(
                connection,
                source=source,
                start_date=start_date,
                end_date=end_date,
                asof=asof,
            )
            return DailyBarCoverageResponse(
                source=report.source,
                start_date=report.start_date,
                end_date=report.end_date,
                asof=report.asof,
                target_instruments=report.target_instruments,
                covered_instruments=report.covered_instruments,
                instrument_coverage_pct=report.instrument_coverage_pct,
                calendar_open_sessions=report.calendar_open_sessions,
                expected_instrument_sessions=report.expected_instrument_sessions,
                observed_unambiguous_bars=report.observed_unambiguous_bars,
                missing_instrument_sessions=report.missing_instrument_sessions,
                session_coverage_pct=report.session_coverage_pct,
                ambiguous_key_count=report.ambiguous_key_count,
                ambiguous_samples=[
                    AmbiguousBarKeyItem(
                        instrument_id=item.instrument_id,
                        trade_date=item.trade_date,
                        source_asof=item.source_asof,
                        variant_count=item.variant_count,
                    )
                    for item in report.ambiguous_samples
                ],
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            connection.close()

    return router
