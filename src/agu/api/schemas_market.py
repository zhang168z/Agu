"""Read-only market-data query endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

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


