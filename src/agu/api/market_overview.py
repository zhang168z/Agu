"""Market overview, daily review, breadth, limits, sentiment, and sector rotation endpoints."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime

from fastapi import APIRouter, HTTPException, Query

from agu.api.schemas_market import (
    _CORE_TABLES,
    IndexBarItem,
    IndexBarsResponse,
    IndexRegimeResponse,
    IndicesOverviewResponse,
    InstrumentCoverageSummary,
    MarketActivityResponse,
    MarketBreadthResponse,
    MarketDailyReviewResponse,
    MarketDataSummaryResponse,
    MarketLimitLadderResponse,
    MarketLimitSummaryResponse,
    MarketRegimeResponse,
    MarketReviewSnapshotListResponse,
    MarketReviewSnapshotResponse,
    MarketReviewSnapshotWriteResponse,
    SectorRotationItem,
    SectorRotationResponse,
    SentimentTrendPointResponse,
    SentimentTrendResponse,
    StyleDivergenceResponse,
    TurnoverExpansionResponse,
)
from agu.config import Settings
from agu.index_regime import calculate_index_regime
from agu.market_activity import calculate_turnover_expansion
from agu.market_breadth import calculate_market_breadth
from agu.market_limit_analysis import (
    calculate_market_limit_ladder,
    calculate_market_limit_report,
)
from agu.market_regime import MarketRegimeInput, calculate_market_regime
from agu.market_review_store import (
    list_market_review_snapshots,
    persist_market_review_snapshot,
)
from agu.market_sentiment import (
    DEFAULT_OVERVIEW_INDICES,
    calculate_indices_overview,
    calculate_sentiment_trend,
)
from agu.sector_rotation import calculate_sector_rotation
from agu.storage import API_WRITE_LOCK, open_api_database


def build_market_overview_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/market-data", tags=["market-data"])
    daily_review_cache: dict[tuple[str, str, str, int, str], MarketDailyReviewResponse] = {}
    daily_review_lock = threading.Lock()

    @router.post(
        "/daily-review/snapshots",
        response_model=MarketReviewSnapshotWriteResponse,
    )
    def save_daily_review_snapshot(
        report: MarketDailyReviewResponse,
    ) -> MarketReviewSnapshotWriteResponse:
        database_path = settings.data_dir / "agu.duckdb"
        if not database_path.is_file():
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            has_table = connection.execute(
                """
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema='main' AND table_name='market_review_versions'
                """
            ).fetchone()[0]
            if not has_table:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Market review persistence is unavailable. "
                        "Initialize schema version 10."
                    ),
                )
            try:
                with API_WRITE_LOCK:
                    result = persist_market_review_snapshot(
                        connection,
                        report.model_dump(mode="json"),
                    )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            snapshot = result.snapshot
            return MarketReviewSnapshotWriteResponse(
                created=result.created,
                snapshot=MarketReviewSnapshotResponse(
                    snapshot_id=snapshot.snapshot_id,
                    trade_date=snapshot.trade_date,
                    asof=snapshot.asof,
                    index_id=snapshot.index_id,
                    payload_hash=snapshot.payload_hash,
                    source_timestamps=snapshot.source_timestamps,
                    report=report,
                    created_at=snapshot.created_at,
                ),
            )
        finally:
            connection.close()

    @router.get(
        "/daily-review/snapshots",
        response_model=MarketReviewSnapshotListResponse,
    )
    def query_daily_review_snapshots(
        start_date: date | None = None,
        end_date: date | None = None,
        index_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> MarketReviewSnapshotListResponse:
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
            has_table = connection.execute(
                """
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema='main' AND table_name='market_review_versions'
                """
            ).fetchone()[0]
            if not has_table:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Market review persistence is unavailable. "
                        "Initialize schema version 10."
                    ),
                )
            try:
                snapshots = list_market_review_snapshots(
                    connection,
                    start_date=start_date,
                    end_date=end_date,
                    index_id=index_id,
                    limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return MarketReviewSnapshotListResponse(
                count=len(snapshots),
                items=[
                    MarketReviewSnapshotResponse(
                        snapshot_id=item.snapshot_id,
                        trade_date=item.trade_date,
                        asof=item.asof,
                        index_id=item.index_id,
                        payload_hash=item.payload_hash,
                        source_timestamps=item.source_timestamps,
                        report=MarketDailyReviewResponse.model_validate(item.report),
                        created_at=item.created_at,
                    )
                    for item in snapshots
                ],
            )
        finally:
            connection.close()

    @router.get("/daily-review", response_model=MarketDailyReviewResponse)
    def daily_review(
        index_id: str,
        trade_date: date,
        asof: datetime,
    ) -> MarketDailyReviewResponse:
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
            asof_utc = asof.astimezone(UTC)
            cutoff = asof_utc.replace(tzinfo=None)
            snap_cnt, snap_max = connection.execute(
                "SELECT COUNT(*), MAX(source_asof) FROM daily_bars WHERE trade_date = ?",
                [trade_date],
            ).fetchone()
            snap_max_str = "" if snap_max is None else str(snap_max)
            effective_asof_key = (
                "latest"
                if (snap_max is None or cutoff >= snap_max)
                else asof_utc.isoformat()
            )
            cache_key = (
                index_id.strip().upper(),
                trade_date.isoformat(),
                effective_asof_key,
                int(snap_cnt),
                snap_max_str,
            )
            with daily_review_lock:
                cached = daily_review_cache.get(cache_key)
            if cached is not None:
                return cached

            try:
                index = calculate_index_regime(
                    connection, index_id, trade_date, asof=asof
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            breadth = calculate_market_breadth(
                connection, trade_date, asof=asof
            )
            limits = calculate_market_limit_report(
                connection, trade_date, asof=asof
            )
            ladder = calculate_market_limit_ladder(
                connection,
                trade_date,
                asof=asof,
                target_report=limits,
            )
            expansion = calculate_turnover_expansion(
                connection, trade_date, asof=asof
            )
            cutoff = asof.astimezone(UTC).replace(tzinfo=None)
            activity_row = connection.execute(
                """
                SELECT COUNT(*) AS observed,
                       COUNT(turnover) AS turnover_count,
                       SUM(turnover) AS total_turnover
                FROM daily_bars b
                JOIN instrument_master i ON i.instrument_id=b.instrument_id
                JOIN trade_calendar c
                  ON c.exchange=i.exchange AND c.trade_date=b.trade_date
                WHERE b.trade_date=? AND c.is_open
                  AND b.source_asof IS NOT NULL AND b.source_asof<=?
                """,
                [trade_date, cutoff],
            ).fetchone()
            activity_observed = int(activity_row[0])
            activity_coverage = int(activity_row[1])
            activity = MarketActivityResponse(
                trade_date=trade_date,
                asof=cutoff,
                observed_instruments=activity_observed,
                turnover_coverage_count=activity_coverage,
                turnover_coverage_pct=(
                    activity_coverage / activity_observed * 100
                    if activity_observed
                    else None
                ),
                total_turnover=activity_row[2],
            )
            limit_coverage = (
                None
                if limits.summary.coverage_pct is None
                else float(limits.summary.coverage_pct)
            )
            regime = calculate_market_regime(
                MarketRegimeInput(
                    index_trend_signal=index.trend_signal,
                    advance_ratio_pct=breadth.advance_ratio_pct,
                    observed_limit_count=limits.observed_count,
                    limit_up_count=limits.summary.limit_up_count,
                    limit_down_count=limits.summary.limit_down_count,
                    limit_coverage_pct=limit_coverage,
                )
            )
            index_payload = IndexRegimeResponse(
                **{
                    field: getattr(index, field)
                    for field in IndexRegimeResponse.model_fields
                }
            )
            breadth_payload = MarketBreadthResponse(
                trade_date=breadth.trade_date,
                asof=breadth.asof,
                observed_count=breadth.observed_count,
                advancers=breadth.advancers,
                decliners=breadth.decliners,
                unchanged=breadth.unchanged,
                missing_previous_count=breadth.missing_previous_count,
                median_return_pct=breadth.median_return_pct,
                advance_decline_ratio=(
                    breadth.advance_decline_ratio
                    if breadth.advance_decline_ratio is None
                    or breadth.advance_decline_ratio != float("inf")
                    else None
                ),
                advance_ratio_pct=breadth.advance_ratio_pct,
            )
            limit_payload = MarketLimitSummaryResponse(
                trade_date=limits.trade_date,
                asof=limits.asof,
                observed_count=limits.observed_count,
                classified_count=limits.classified_count,
                unknown_count=limits.summary.unknown_count,
                limit_up_count=limits.summary.limit_up_count,
                one_word_limit_up_count=limits.summary.one_word_limit_up_count,
                touched_up_unsealed_count=limits.summary.touched_up_unsealed_count,
                limit_down_count=limits.summary.limit_down_count,
                one_word_limit_down_count=limits.summary.one_word_limit_down_count,
                touched_down_unsealed_count=limits.summary.touched_down_unsealed_count,
                coverage_pct=limit_coverage,
            )
            ladder_payload = MarketLimitLadderResponse(
                trade_date=ladder.trade_date,
                asof=asof.astimezone(UTC),
                lookback_sessions=ladder.lookback_sessions,
                classified_instruments=ladder.classified_instruments,
                streak_known_count=ladder.streak_known_count,
                streak_unknown_count=ladder.streak_unknown_count,
                first_board_count=ladder.first_board_count,
                second_board_count=ladder.second_board_count,
                third_board_count=ladder.third_board_count,
                four_plus_board_count=ladder.four_plus_board_count,
                max_known_board_height=ladder.max_known_board_height,
                promotion_sample_count=ladder.promotion_sample_count,
                promoted_count=ladder.promoted_count,
                promotion_rate_pct=(
                    None
                    if ladder.promotion_rate_pct is None
                    else float(ladder.promotion_rate_pct)
                ),
                streak_coverage_pct=ladder.streak_coverage_pct,
            )
            expansion_payload = TurnoverExpansionResponse(
                trade_date=expansion.trade_date,
                asof=expansion.asof,
                current_observed_instruments=expansion.current_observed_instruments,
                matched_previous_bars=expansion.matched_previous_bars,
                matched_turnover_instruments=expansion.matched_turnover_instruments,
                turnover_coverage_pct=expansion.turnover_coverage_pct,
                current_turnover=expansion.current_turnover,
                previous_turnover=expansion.previous_turnover,
                expansion_pct=expansion.expansion_pct,
            )
            regime_payload = MarketRegimeResponse(
                trade_date=trade_date,
                asof=asof.astimezone(UTC),
                index_id=index_id,
                phase=regime.phase,
                score=regime.score,
                available_components=regime.available_components,
                coverage_pct=regime.coverage_pct,
                index_trend_signal=index.trend_signal,
                advance_ratio_pct=breadth.advance_ratio_pct,
                limit_up_count=limits.summary.limit_up_count,
                limit_down_count=limits.summary.limit_down_count,
                limit_coverage_pct=limit_coverage,
                component_scores=regime.component_scores,
                explanation=regime.explanation,
            )
            warnings: list[str] = []
            if breadth.advance_ratio_pct is None:
                warnings.append("Market breadth is unavailable or has no comparable closes.")
            if limit_coverage is None or limit_coverage < 50:
                warnings.append("Price-limit classification coverage is below 50%.")
            if (
                ladder.streak_coverage_pct is None
                or ladder.streak_coverage_pct < 50
            ):
                warnings.append("Known limit-up streak coverage is below 50%.")
            if (
                expansion.turnover_coverage_pct is None
                or expansion.turnover_coverage_pct < 50
            ):
                warnings.append("Matched-session turnover coverage is below 50%.")
            if index.trend_signal in {"no_data", "insufficient_history"}:
                warnings.append("Selected index trend history is unavailable or insufficient.")
            if regime.phase == "insufficient_data":
                warnings.append(
                    "Fewer than two independent market-regime components are available."
                )
            response = MarketDailyReviewResponse(
                trade_date=trade_date,
                asof=asof.astimezone(UTC),
                index=index_payload,
                breadth=breadth_payload,
                activity=activity,
                turnover_expansion=expansion_payload,
                limits=limit_payload,
                ladder=ladder_payload,
                regime=regime_payload,
                warnings=warnings,
            )
            with daily_review_lock:
                if len(daily_review_cache) >= 16:
                    daily_review_cache.clear()
                daily_review_cache[cache_key] = response
            return response
        finally:
            connection.close()

    @router.get("/summary", response_model=MarketDataSummaryResponse)
    def market_data_summary() -> MarketDataSummaryResponse:
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            row_counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in _CORE_TABLES
            }
            date_range = connection.execute(
                "SELECT MIN(trade_date), MAX(trade_date), MAX(source_asof) FROM daily_bars"
            ).fetchone()
            latest_trade_date = date_range[1]
            raw_latest_asof = date_range[2]
            latest_source_asof = (
                raw_latest_asof.replace(tzinfo=UTC)
                if raw_latest_asof is not None and raw_latest_asof.tzinfo is None
                else raw_latest_asof
            )
            covered_inst = int(
                connection.execute(
                    "SELECT COUNT(DISTINCT instrument_id) FROM daily_bars"
                ).fetchone()[0]
            )
            total_inst = int(
                connection.execute(
                    "SELECT COUNT(*) FROM instrument_master WHERE instrument_type = 'stock'"
                ).fetchone()[0]
            )
            unknown_listing_date_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM instrument_master "
                    "WHERE instrument_type = 'stock' AND list_date IS NULL"
                ).fetchone()[0]
            )
            calendar_exchanges = [
                str(row[0])
                for row in connection.execute(
                    "SELECT DISTINCT exchange FROM trade_calendar "
                    "WHERE is_open = TRUE ORDER BY exchange"
                ).fetchall()
            ]
            has_fin_versions = int(
                connection.execute(
                    "SELECT COUNT(*) FROM information_schema.tables "
                    "WHERE table_schema = 'main' AND table_name = 'financial_report_versions'"
                ).fetchone()[0]
            )
            financial_sources = (
                [
                    str(row[0])
                    for row in connection.execute(
                        "SELECT DISTINCT source FROM financial_report_versions ORDER BY source"
                    ).fetchall()
                ]
                if has_fin_versions
                else []
            )
            coverage_pct = (
                round(covered_inst / total_inst * 100.0, 2) if total_inst > 0 else None
            )
            is_sample_pool = (
                (coverage_pct is not None and coverage_pct < 20.0)
                or (total_inst == 0 and covered_inst > 0)
            )
            return MarketDataSummaryResponse(
                database_path=str(settings.data_dir / "agu.duckdb"),
                row_counts=row_counts,
                daily_bars_start=date_range[0],
                daily_bars_end=latest_trade_date,
                latest_trade_date=latest_trade_date,
                latest_source_asof=latest_source_asof,
                instrument_coverage=InstrumentCoverageSummary(
                    covered_daily_bar_instruments=covered_inst,
                    total_master_instruments=total_inst,
                    coverage_pct=coverage_pct,
                    is_sample_pool=is_sample_pool,
                ),
                unknown_listing_date_count=unknown_listing_date_count,
                calendar_exchanges=calendar_exchanges,
                financial_sources=financial_sources,
            )
        finally:
            connection.close()


    @router.get("/sectors/rotation", response_model=SectorRotationResponse)
    def sector_rotation(
        trade_date: date,
        asof: datetime,
        limit: int = Query(default=30, ge=1, le=200),
        sector_type: str | None = None,
        sort_by: str = Query(default="return_5d_pct"),
        benchmark_index_id: str | None = Query(default="000300.SH"),
    ) -> SectorRotationResponse:
        if asof.tzinfo is None:
            raise HTTPException(status_code=422, detail="asof must include a timezone offset")
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            try:
                result = calculate_sector_rotation(
                    connection,
                    trade_date,
                    asof=asof,
                    limit=limit,
                    sector_type=sector_type,
                    sort_by=sort_by,
                    benchmark_index_id=benchmark_index_id,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return SectorRotationResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                benchmark_index_id=result.benchmark_index_id,
                sort_by=result.sort_by,
                sector_type=result.sector_type,
                items=[
                    SectorRotationItem(
                        sector_id=item.sector_id,
                        sector_name=item.sector_name,
                        sector_type=item.sector_type,
                        latest_trade_date=item.latest_trade_date,
                        latest_close=item.latest_close,
                        return_1d_pct=item.return_1d_pct,
                        return_5d_pct=item.return_5d_pct,
                        return_10d_pct=item.return_10d_pct,
                        return_20d_pct=item.return_20d_pct,
                        rs_5d_pct=item.rs_5d_pct,
                        rs_20d_pct=item.rs_20d_pct,
                        turnover_ratio_5d=item.turnover_ratio_5d,
                        rank_5d=item.rank_5d,
                        rank_20d=item.rank_20d,
                        rank_change=item.rank_change,
                        rotation_stage=item.rotation_stage,
                        member_count=item.member_count,
                        turnover_share_pct=item.turnover_share_pct,
                    )
                    for item in result.items
                ],
            )
        finally:
            connection.close()

    @router.get("/indices/overview", response_model=IndicesOverviewResponse)
    def indices_overview(
        trade_date: date,
        asof: datetime,
        index_ids: str | None = None,
    ) -> IndicesOverviewResponse:
        if asof.tzinfo is None:
            raise HTTPException(status_code=422, detail="asof must include a timezone offset")
        parsed_ids = (
            tuple(item.strip() for item in index_ids.split(",") if item.strip())
            if index_ids is not None and index_ids.strip()
            else DEFAULT_OVERVIEW_INDICES
        )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            try:
                overview = calculate_indices_overview(
                    connection, trade_date, asof=asof, index_ids=parsed_ids
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return IndicesOverviewResponse(
                trade_date=overview.trade_date,
                asof=overview.asof,
                bullish_count=overview.bullish_count,
                mixed_count=overview.mixed_count,
                bearish_count=overview.bearish_count,
                unavailable_count=overview.unavailable_count,
                style_divergence=StyleDivergenceResponse(
                    large_cap_index_id=overview.style_divergence.large_cap_index_id,
                    growth_index_id=overview.style_divergence.growth_index_id,
                    growth_vs_large_5d_pct=overview.style_divergence.growth_vs_large_5d_pct,
                    growth_vs_large_20d_pct=overview.style_divergence.growth_vs_large_20d_pct,
                    style_bias=overview.style_divergence.style_bias,
                ),
                items=[
                    IndexRegimeResponse(
                        **{
                            field: getattr(item, field)
                            for field in IndexRegimeResponse.model_fields
                        }
                    )
                    for item in overview.items
                ],
            )
        finally:
            connection.close()

    @router.get("/sentiment/trend", response_model=SentimentTrendResponse)
    def sentiment_trend(
        trade_date: date,
        asof: datetime,
        lookback_sessions: int = Query(default=20, ge=5, le=60),
    ) -> SentimentTrendResponse:
        if asof.tzinfo is None:
            raise HTTPException(status_code=422, detail="asof must include a timezone offset")
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            try:
                trend = calculate_sentiment_trend(
                    connection,
                    trade_date,
                    asof=asof,
                    lookback_sessions=lookback_sessions,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return SentimentTrendResponse(
                trade_date=trend.trade_date,
                asof=trend.asof,
                lookback_sessions=trend.lookback_sessions,
                sessions_count=trend.sessions_count,
                strong_breadth_sessions=trend.strong_breadth_sessions,
                weak_breadth_sessions=trend.weak_breadth_sessions,
                latest_advance_ratio_pct=trend.latest_advance_ratio_pct,
                latest_net_strong_count=trend.latest_net_strong_count,
                items=[
                    SentimentTrendPointResponse(
                        trade_date=item.trade_date,
                        observed_count=item.observed_count,
                        advancers=item.advancers,
                        decliners=item.decliners,
                        unchanged=item.unchanged,
                        advance_ratio_pct=item.advance_ratio_pct,
                        median_return_pct=item.median_return_pct,
                        total_turnover=item.total_turnover,
                        up_5pct_count=item.up_5pct_count,
                        down_5pct_count=item.down_5pct_count,
                        net_strong_count=item.net_strong_count,
                        limit_up_proxy_count=item.limit_up_proxy_count,
                        limit_down_proxy_count=item.limit_down_proxy_count,
                        big_drawdown_count=item.big_drawdown_count,
                        volume_ratio_5d=item.volume_ratio_5d,
                        volume_ratio_20d=item.volume_ratio_20d,
                        prev_limit_up_premium_pct=item.prev_limit_up_premium_pct,
                    )
                    for item in trend.items
                ],
            )
        finally:
            connection.close()

    @router.get("/indices/regime", response_model=IndexRegimeResponse)
    def index_regime(index_id: str, trade_date: date, asof: datetime) -> IndexRegimeResponse:
        if asof.tzinfo is None:
            raise HTTPException(status_code=422, detail="asof must include a timezone offset")
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            result = calculate_index_regime(connection, index_id, trade_date, asof=asof)
            values = {
                field: getattr(result, field)
                for field in IndexRegimeResponse.model_fields
            }
            return IndexRegimeResponse(**values)
        finally:
            connection.close()

    @router.get("/indices/daily-bars", response_model=IndexBarsResponse)
    def query_index_bars(
        index_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = Query(default=500, ge=1, le=2_000),
    ) -> IndexBarsResponse:
        if not index_id.strip():
            raise HTTPException(status_code=422, detail="index_id cannot be empty")
        if start_date is not None and end_date is not None and start_date > end_date:
            raise HTTPException(status_code=422, detail="start_date must not be after end_date")
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            sql = """
                SELECT index_id,trade_date,open,high,low,close,volume,turnover,
                       source,source_asof
                FROM index_daily_bars WHERE index_id=?
            """
            params: list[object] = [index_id]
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
                IndexBarItem(
                    index_id=row[0], trade_date=row[1], open=row[2], high=row[3],
                    low=row[4], close=row[5], volume=row[6], turnover=row[7],
                    source=row[8], source_asof=row[9],
                )
                for row in rows
            ]
            return IndexBarsResponse(items=items, count=len(items))
        finally:
            connection.close()


    @router.get("/activity/turnover-expansion", response_model=TurnoverExpansionResponse)
    def turnover_expansion(
        trade_date: date,
        asof: datetime,
    ) -> TurnoverExpansionResponse:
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
            result = calculate_turnover_expansion(
                connection, trade_date, asof=asof
            )
            return TurnoverExpansionResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                current_observed_instruments=result.current_observed_instruments,
                matched_previous_bars=result.matched_previous_bars,
                matched_turnover_instruments=result.matched_turnover_instruments,
                turnover_coverage_pct=result.turnover_coverage_pct,
                current_turnover=result.current_turnover,
                previous_turnover=result.previous_turnover,
                expansion_pct=result.expansion_pct,
            )
        finally:
            connection.close()

    @router.get("/activity", response_model=MarketActivityResponse)
    def market_activity(trade_date: date, asof: datetime) -> MarketActivityResponse:
        if asof.tzinfo is None:
            raise HTTPException(status_code=422, detail="asof must include a timezone offset")
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            cutoff = asof.astimezone(UTC).replace(tzinfo=None)
            row = connection.execute(
                """
                SELECT COUNT(*) AS observed,
                       COUNT(turnover) AS turnover_count,
                       SUM(turnover) AS total_turnover
                FROM daily_bars b
                JOIN instrument_master i ON i.instrument_id=b.instrument_id
                JOIN trade_calendar c
                  ON c.exchange=i.exchange AND c.trade_date=b.trade_date
                WHERE b.trade_date=? AND c.is_open
                  AND b.source_asof IS NOT NULL AND b.source_asof<=?
                """,
                [trade_date, cutoff],
            ).fetchone()
            observed, coverage, total = int(row[0]), int(row[1]), row[2]
            return MarketActivityResponse(
                trade_date=trade_date,
                asof=cutoff,
                observed_instruments=observed,
                turnover_coverage_count=coverage,
                turnover_coverage_pct=(coverage / observed * 100) if observed else None,
                total_turnover=total,
            )
        finally:
            connection.close()


    @router.get("/limits/summary", response_model=MarketLimitSummaryResponse)
    def market_limit_summary(
        trade_date: date,
        asof: datetime,
    ) -> MarketLimitSummaryResponse:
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
            report = calculate_market_limit_report(connection, trade_date, asof=asof)
            summary = report.summary
            return MarketLimitSummaryResponse(
                trade_date=report.trade_date,
                asof=report.asof,
                observed_count=report.observed_count,
                classified_count=report.classified_count,
                unknown_count=summary.unknown_count,
                limit_up_count=summary.limit_up_count,
                one_word_limit_up_count=summary.one_word_limit_up_count,
                touched_up_unsealed_count=summary.touched_up_unsealed_count,
                limit_down_count=summary.limit_down_count,
                one_word_limit_down_count=summary.one_word_limit_down_count,
                touched_down_unsealed_count=summary.touched_down_unsealed_count,
                coverage_pct=(
                    None if summary.coverage_pct is None else float(summary.coverage_pct)
                ),
            )
        finally:
            connection.close()



    @router.get("/limits/ladder", response_model=MarketLimitLadderResponse)
    def market_limit_ladder(
        trade_date: date,
        asof: datetime,
        lookback_sessions: int = Query(default=20, ge=2, le=60),
    ) -> MarketLimitLadderResponse:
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
            report = calculate_market_limit_report(connection, trade_date, asof=asof)
            ladder = calculate_market_limit_ladder(
                connection,
                trade_date,
                asof=asof,
                lookback_sessions=lookback_sessions,
                target_report=report,
            )
            return MarketLimitLadderResponse(
                trade_date=ladder.trade_date,
                asof=asof.astimezone(UTC),
                lookback_sessions=ladder.lookback_sessions,
                classified_instruments=ladder.classified_instruments,
                streak_known_count=ladder.streak_known_count,
                streak_unknown_count=ladder.streak_unknown_count,
                first_board_count=ladder.first_board_count,
                second_board_count=ladder.second_board_count,
                third_board_count=ladder.third_board_count,
                four_plus_board_count=ladder.four_plus_board_count,
                max_known_board_height=ladder.max_known_board_height,
                promotion_sample_count=ladder.promotion_sample_count,
                promoted_count=ladder.promoted_count,
                promotion_rate_pct=(
                    None
                    if ladder.promotion_rate_pct is None
                    else float(ladder.promotion_rate_pct)
                ),
                streak_coverage_pct=ladder.streak_coverage_pct,
            )
        finally:
            connection.close()

    @router.get("/regime/summary", response_model=MarketRegimeResponse)
    def market_regime_summary(
        index_id: str,
        trade_date: date,
        asof: datetime,
    ) -> MarketRegimeResponse:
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
            index = calculate_index_regime(connection, index_id, trade_date, asof=asof)
            breadth = calculate_market_breadth(connection, trade_date, asof=asof)
            limits = calculate_market_limit_report(connection, trade_date, asof=asof)
            limit_coverage = (
                None
                if limits.summary.coverage_pct is None
                else float(limits.summary.coverage_pct)
            )
            regime = calculate_market_regime(
                MarketRegimeInput(
                    index_trend_signal=index.trend_signal,
                    advance_ratio_pct=breadth.advance_ratio_pct,
                    observed_limit_count=limits.observed_count,
                    limit_up_count=limits.summary.limit_up_count,
                    limit_down_count=limits.summary.limit_down_count,
                    limit_coverage_pct=limit_coverage,
                )
            )
            return MarketRegimeResponse(
                trade_date=trade_date,
                asof=asof.astimezone(UTC),
                index_id=index_id,
                phase=regime.phase,
                score=regime.score,
                available_components=regime.available_components,
                coverage_pct=regime.coverage_pct,
                index_trend_signal=index.trend_signal,
                advance_ratio_pct=breadth.advance_ratio_pct,
                limit_up_count=limits.summary.limit_up_count,
                limit_down_count=limits.summary.limit_down_count,
                limit_coverage_pct=limit_coverage,
                component_scores=regime.component_scores,
                explanation=regime.explanation,
            )
        finally:
            connection.close()

    @router.get("/breadth", response_model=MarketBreadthResponse)
    def market_breadth(
        trade_date: date,
        asof: datetime,
    ) -> MarketBreadthResponse:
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
            result = calculate_market_breadth(connection, trade_date, asof=asof)
            ratio = result.advance_decline_ratio
            return MarketBreadthResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                observed_count=result.observed_count,
                advancers=result.advancers,
                decliners=result.decliners,
                unchanged=result.unchanged,
                missing_previous_count=result.missing_previous_count,
                median_return_pct=result.median_return_pct,
                advance_decline_ratio=ratio if ratio is None or ratio != float("inf") else None,
                advance_ratio_pct=result.advance_ratio_pct,
            )
        finally:
            connection.close()

    return router
