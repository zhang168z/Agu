"""Read-only market-data query endpoints."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from agu.adjustments import load_adjustment_factor_history
from agu.config import Settings
from agu.daily_bar_history import query_daily_bars_asof
from agu.financial_reports import query_financial_reports_asof
from agu.fundamental_analysis import build_fundamental_snapshot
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
from agu.market_scanner import MarketScanRequest, run_market_scan
from agu.market_sentiment import (
    DEFAULT_OVERVIEW_INDICES,
    calculate_indices_overview,
    calculate_sentiment_trend,
)
from agu.quality import daily_bar_coverage_report
from agu.sector_rotation import calculate_sector_rotation
from agu.storage import API_WRITE_LOCK, open_api_database
from agu.technical_analysis import calculate_technical_analysis
from agu.technical_screen import calculate_technical_screen

_CORE_TABLES = (
    "instrument_master",
    "instrument_master_versions",
    "trade_calendar",
    "trade_calendar_versions",
    "daily_bars",
    "daily_bar_versions",
    "financial_report_versions",
    "market_review_versions",
    "strategy_versions",
    "strategy_version_events",
    "adjustment_factors",
    "instrument_classifications",
    "data_batches",
)


class InstrumentCoverageSummary(BaseModel):
    covered_daily_bar_instruments: int
    total_master_instruments: int
    coverage_pct: float | None
    is_sample_pool: bool


class MarketDataSummaryResponse(BaseModel):
    database_path: str
    row_counts: dict[str, int]
    daily_bars_start: date | None
    daily_bars_end: date | None
    latest_trade_date: date | None = None
    latest_source_asof: datetime | None = None
    instrument_coverage: InstrumentCoverageSummary | None = None
    unknown_listing_date_count: int = 0
    calendar_exchanges: list[str] = Field(default_factory=list)
    financial_sources: list[str] = Field(default_factory=list)


class DailyBarItem(BaseModel):
    instrument_id: str
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal | None
    source: str
    source_asof: datetime | None


class DailyBarsResponse(BaseModel):
    items: list[DailyBarItem]
    count: int
    limit: int


class AdjustmentFactorItem(BaseModel):
    instrument_id: str
    trade_date: date
    adj_factor: Decimal
    source: str
    source_asof: datetime
    ingested_at: datetime
    payload_hash: str


class AdjustmentFactorHistoryResponse(BaseModel):
    source: str
    asof: datetime
    count: int
    history_basis: str
    items: list[AdjustmentFactorItem]


class DailyBarHistoryResponse(BaseModel):
    source: str
    asof: datetime
    count: int
    ambiguous_keys: int
    history_basis: str
    items: list[DailyBarItem]


class AmbiguousBarKeyItem(BaseModel):
    instrument_id: str
    trade_date: date
    source_asof: datetime
    variant_count: int


class DailyBarCoverageResponse(BaseModel):
    source: str
    start_date: date
    end_date: date
    asof: datetime
    target_instruments: int
    covered_instruments: int
    instrument_coverage_pct: float | None
    calendar_open_sessions: int
    expected_instrument_sessions: int | None
    observed_unambiguous_bars: int
    missing_instrument_sessions: int | None
    session_coverage_pct: float | None
    ambiguous_key_count: int
    ambiguous_samples: list[AmbiguousBarKeyItem]


class FinancialReportItem(BaseModel):
    instrument_id: str
    statement_type: str
    period_end: date
    period_basis: str
    announcement_at: datetime
    currency: str
    metrics: dict[str, Decimal | None]
    source: str
    source_asof: datetime


class FinancialReportHistoryResponse(BaseModel):
    source: str
    asof: datetime
    count: int
    ambiguous_keys: int
    history_basis: str
    items: list[FinancialReportItem]


class FundamentalSnapshotResponse(BaseModel):
    instrument_id: str
    source: str
    asof: datetime
    report_count: int
    ambiguous_keys: int
    latest_income_period: date | None
    report_age_days: int | None
    data_quality: str
    quality_profile: str
    quality_flags: list[str]
    revenue_ttm: Decimal | None
    revenue_yoy_pct: Decimal | None
    parent_net_profit_ttm: Decimal | None
    parent_net_profit_yoy_pct: Decimal | None
    operating_cash_flow_ttm: Decimal | None
    cashflow_to_profit_ratio: Decimal | None
    total_assets: Decimal | None
    total_liabilities: Decimal | None
    parent_equity: Decimal | None
    debt_to_asset_pct: Decimal | None
    roe_pct: Decimal | None
    gross_margin_pct: Decimal | None
    net_margin_pct: Decimal | None
    warnings: list[str]


class MarketReviewSnapshotResponse(BaseModel):
    snapshot_id: str
    trade_date: date
    asof: datetime
    index_id: str
    payload_hash: str
    source_timestamps: dict[str, str | None]
    report: MarketDailyReviewResponse
    created_at: datetime


class MarketReviewSnapshotWriteResponse(BaseModel):
    created: bool
    snapshot: MarketReviewSnapshotResponse


class MarketReviewSnapshotListResponse(BaseModel):
    count: int
    items: list[MarketReviewSnapshotResponse]


class SectorRotationItem(BaseModel):
    sector_id: str
    sector_name: str
    sector_type: str
    latest_trade_date: date | None
    latest_close: Decimal | None
    return_1d_pct: float | None = None
    return_5d_pct: float | None
    return_10d_pct: float | None = None
    return_20d_pct: float | None
    rs_5d_pct: float | None = None
    rs_20d_pct: float | None = None
    turnover_ratio_5d: float | None = None
    rank_5d: int | None = None
    rank_20d: int | None = None
    rank_change: int | None = None
    rotation_stage: str = "insufficient_history"
    member_count: int | None
    turnover_share_pct: float | None = None


class SectorRotationResponse(BaseModel):
    trade_date: date
    asof: datetime
    benchmark_index_id: str | None = None
    sort_by: str = "return_5d_pct"
    sector_type: str | None = None
    items: list[SectorRotationItem]


class StyleDivergenceResponse(BaseModel):
    large_cap_index_id: str
    growth_index_id: str
    growth_vs_large_5d_pct: float | None
    growth_vs_large_20d_pct: float | None
    style_bias: str


class IndicesOverviewResponse(BaseModel):
    trade_date: date
    asof: datetime
    bullish_count: int
    mixed_count: int
    bearish_count: int
    unavailable_count: int
    style_divergence: StyleDivergenceResponse
    items: list[IndexRegimeResponse]


class SentimentTrendPointResponse(BaseModel):
    trade_date: date
    observed_count: int
    advancers: int
    decliners: int
    unchanged: int
    advance_ratio_pct: float | None
    median_return_pct: float | None
    total_turnover: Decimal | None
    up_5pct_count: int
    down_5pct_count: int
    net_strong_count: int
    limit_up_proxy_count: int = 0
    limit_down_proxy_count: int = 0
    big_drawdown_count: int = 0
    volume_ratio_5d: float | None = None
    volume_ratio_20d: float | None = None
    prev_limit_up_premium_pct: float | None = None


class SentimentTrendResponse(BaseModel):
    trade_date: date
    asof: datetime
    lookback_sessions: int
    sessions_count: int
    strong_breadth_sessions: int
    weak_breadth_sessions: int
    latest_advance_ratio_pct: float | None
    latest_net_strong_count: int | None
    items: list[SentimentTrendPointResponse]


class IndexRegimeResponse(BaseModel):
    index_id: str
    requested_trade_date: date
    asof: datetime
    latest_trade_date: date | None
    observed_bars: int
    latest_close: float | None
    return_5d_pct: float | None
    return_20d_pct: float | None
    sma20: float | None
    sma60: float | None
    annualized_volatility_20d_pct: float | None
    max_drawdown_60d_pct: float | None
    trend_signal: str


class IndexBarItem(BaseModel):
    index_id: str
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal | None
    source: str
    source_asof: datetime | None


class IndexBarsResponse(BaseModel):
    items: list[IndexBarItem]
    count: int


class TurnoverExpansionResponse(BaseModel):
    trade_date: date
    asof: datetime
    current_observed_instruments: int
    matched_previous_bars: int
    matched_turnover_instruments: int
    turnover_coverage_pct: float | None
    current_turnover: Decimal | None
    previous_turnover: Decimal | None
    expansion_pct: Decimal | None


class MarketActivityResponse(BaseModel):
    trade_date: date
    asof: datetime
    observed_instruments: int
    turnover_coverage_count: int
    turnover_coverage_pct: float | None
    total_turnover: Decimal | None


class MarketLimitLadderResponse(BaseModel):
    trade_date: date
    asof: datetime
    lookback_sessions: int
    classified_instruments: int
    streak_known_count: int
    streak_unknown_count: int
    first_board_count: int
    second_board_count: int
    third_board_count: int
    four_plus_board_count: int
    max_known_board_height: int | None
    promotion_sample_count: int
    promoted_count: int
    promotion_rate_pct: float | None
    streak_coverage_pct: float | None


class MarketLimitSummaryResponse(BaseModel):
    trade_date: date
    asof: datetime
    observed_count: int
    classified_count: int
    unknown_count: int
    limit_up_count: int
    one_word_limit_up_count: int
    touched_up_unsealed_count: int
    limit_down_count: int
    one_word_limit_down_count: int
    touched_down_unsealed_count: int
    coverage_pct: float | None


class MarketRegimeResponse(BaseModel):
    trade_date: date
    asof: datetime
    index_id: str
    phase: str
    score: int | None
    available_components: int
    coverage_pct: float
    index_trend_signal: str
    advance_ratio_pct: float | None
    limit_up_count: int
    limit_down_count: int
    limit_coverage_pct: float | None
    component_scores: dict[str, int | None]
    explanation: str


class TechnicalCandidateResponse(BaseModel):
    instrument_id: str
    name: str
    exchange: str
    board: str
    security_status: str
    trade_date: date
    close: float
    history_bars: int
    quality_status: str
    return_5d_pct: float | None
    return_20d_pct: float | None
    sma20: float | None
    sma60: float | None
    rsi14: float | None
    relative_volume20: float | None
    atr14_pct: float | None
    score: int | None
    reasons: list[str]
    risk_flags: list[str]


class MarketScanRequestPayload(BaseModel):
    trade_date: date
    asof: datetime
    source: str | None = None
    lookback_sessions: int = 120
    benchmark_index_id: str | None = "000300.SH"
    preset: str | None = None
    exchanges: list[str] | None = None
    min_close: float | None = None
    max_close: float | None = None
    min_change_pct: float | None = None
    max_change_pct: float | None = None
    min_return_5d_pct: float | None = None
    max_return_5d_pct: float | None = None
    min_return_20d_pct: float | None = None
    max_return_20d_pct: float | None = None
    min_rsi14: float | None = None
    max_rsi14: float | None = None
    min_volume_ratio_20: float | None = None
    max_volume_ratio_20: float | None = None
    min_atr14_pct: float | None = None
    max_atr14_pct: float | None = None
    min_rs_20d_pct: float | None = None
    min_avg_turnover_20: float | None = None
    required_signals: list[str] = []
    any_signals: list[str] = []
    exclude_st: bool = True
    min_bars: int = 20
    sort_by: str = "score"
    limit: int = 50


class MarketScanCandidateResponse(BaseModel):
    instrument_id: str
    name: str
    exchange: str
    trade_date: date
    close: float
    change_pct: float | None
    observed_bars: int
    return_5d_pct: float | None
    return_20d_pct: float | None
    rs_20d_pct: float | None
    ma20: float | None
    ma60: float | None
    rsi14: float | None
    macd_dif: float | None
    kdj_k: float | None
    volume_ratio_20: float | None
    atr14_pct: float | None
    avg_turnover_20: float | None = None
    score: int
    signals: list[str]
    signal_codes: list[str]
    risk_flags: list[str]


class MarketScanResponse(BaseModel):
    trade_date: date
    asof: datetime
    preset: str | None
    benchmark_index_id: str | None
    total_scanned: int
    eligible_count: int
    matched_count: int
    excluded_st_count: int
    insufficient_history_count: int
    ambiguous_keys: int
    items: list[MarketScanCandidateResponse]
    warnings: list[str]
    disclaimer: str


class TechnicalScreenResponse(BaseModel):
    trade_date: date
    asof: datetime
    observed_instruments: int
    eligible_instruments: int
    excluded_instruments: int
    lookback_sessions: int
    universe_instruments: int
    universe_classification_coverage_pct: float | None
    universe_data_warnings: list[str]
    universe_basis: str
    items: list[TechnicalCandidateResponse]


class TechnicalIndicatorPointResponse(BaseModel):
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int
    turnover: float | None
    change_pct: float | None
    ma5: float | None
    ma10: float | None
    ma20: float | None
    ma60: float | None
    macd_dif: float | None
    macd_dea: float | None
    macd_hist: float | None
    rsi14: float | None
    kdj_k: float | None
    kdj_d: float | None
    kdj_j: float | None
    boll_upper: float | None
    boll_mid: float | None
    boll_lower: float | None
    boll_bandwidth_pct: float | None
    atr14: float | None
    atr14_pct: float | None
    vol_ma5: float | None
    vol_ma20: float | None
    volume_ratio_20: float | None


class TechnicalSignalResponse(BaseModel):
    code: str
    name: str
    category: str
    direction: str
    evidence: dict[str, float | int | str | bool]


class PriceLevelResponse(BaseModel):
    kind: str
    price: float
    distance_pct: float
    basis: str
    reference_date: date | None


class RelativeStrengthResponse(BaseModel):
    benchmark_index_id: str | None
    available: bool
    aligned_sessions: int
    rs_5d_pct: float | None
    rs_20d_pct: float | None
    rs_60d_pct: float | None
    unavailable_reason: str | None


class TechnicalAnalysisResponse(BaseModel):
    instrument_id: str
    instrument_name: str | None
    exchange: str | None
    source: str | None
    requested_trade_date: date
    latest_trade_date: date | None
    asof: datetime
    lookback_sessions: int
    observed_bars: int
    ambiguous_keys: int
    data_quality: str
    latest: TechnicalIndicatorPointResponse | None
    return_5d_pct: float | None
    return_20d_pct: float | None
    return_60d_pct: float | None
    relative_strength: RelativeStrengthResponse
    signals: list[TechnicalSignalResponse]
    support_levels: list[PriceLevelResponse]
    resistance_levels: list[PriceLevelResponse]
    series: list[TechnicalIndicatorPointResponse]
    warnings: list[str]
    disclaimer: str


class MarketBreadthResponse(BaseModel):
    trade_date: date
    asof: datetime
    observed_count: int
    advancers: int
    decliners: int
    unchanged: int
    missing_previous_count: int
    median_return_pct: float | None
    advance_decline_ratio: float | None
    advance_ratio_pct: float | None


class MarketDailyReviewResponse(BaseModel):
    trade_date: date
    asof: datetime
    index: IndexRegimeResponse
    breadth: MarketBreadthResponse
    activity: MarketActivityResponse
    turnover_expansion: TurnoverExpansionResponse
    limits: MarketLimitSummaryResponse
    ladder: MarketLimitLadderResponse
    regime: MarketRegimeResponse
    warnings: list[str]


def build_market_data_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/market-data", tags=["market-data"])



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
            index = calculate_index_regime(
                connection, index_id, trade_date, asof=asof
            )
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
                advance_decline_ratio=breadth.advance_decline_ratio,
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
            return MarketDailyReviewResponse(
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
        clean_instrument_id = instrument_id.strip()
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
                          AND source_asof <= ? AND ingested_at <= ?
                        ORDER BY source
                        """,
                        [clean_instrument_id.upper(), cutoff, cutoff],
                    ).fetchall()
                ]
                if not sources:
                    sources = [
                        str(row[0])
                        for row in connection.execute(
                            """
                            SELECT DISTINCT source FROM financial_report_versions
                            WHERE source_asof <= ? AND ingested_at <= ?
                            ORDER BY source
                            """,
                            [cutoff, cutoff],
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
