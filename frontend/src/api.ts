export interface InstrumentCoverageSummary {
  covered_daily_bar_instruments: number;
  total_master_instruments: number;
  coverage_pct: number | null;
  is_sample_pool: boolean;
}

export interface MarketDataSummary {
  database_path: string;
  row_counts: Record<string, number>;
  daily_bars_start: string | null;
  daily_bars_end: string | null;
  latest_trade_date?: string | null;
  latest_source_asof?: string | null;
  instrument_coverage?: InstrumentCoverageSummary | null;
  unknown_listing_date_count?: number;
  calendar_exchanges?: string[];
  financial_sources?: string[];
}

export interface MarketBreadth {
  trade_date: string;
  asof: string;
  observed_count: number;
  advancers: number;
  decliners: number;
  unchanged: number;
  missing_previous_count: number;
  median_return_pct: number | null;
  advance_decline_ratio: number | null;
  advance_ratio_pct: number | null;
}

export interface MarketActivity {
  trade_date: string;
  asof: string;
  observed_instruments: number;
  turnover_coverage_count: number;
  turnover_coverage_pct: number | null;
  total_turnover: string | null;
}

export interface TurnoverExpansion {
  current_observed_instruments: number;
  matched_previous_bars: number;
  matched_turnover_instruments: number;
  turnover_coverage_pct: number | null;
  current_turnover: string | null;
  previous_turnover: string | null;
  expansion_pct: string | null;
}

export interface MarketLimits {
  observed_count: number;
  classified_count: number;
  unknown_count: number;
  limit_up_count: number;
  one_word_limit_up_count: number;
  touched_up_unsealed_count: number;
  limit_down_count: number;
  one_word_limit_down_count: number;
  touched_down_unsealed_count: number;
  coverage_pct: number | null;
}

export interface LimitLadder {
  classified_instruments: number;
  streak_known_count: number;
  streak_unknown_count: number;
  first_board_count: number;
  second_board_count: number;
  third_board_count: number;
  four_plus_board_count: number;
  max_known_board_height: number | null;
  promotion_sample_count: number;
  promoted_count: number;
  promotion_rate_pct: number | null;
  streak_coverage_pct: number | null;
}

export interface MarketRegime {
  phase: string;
  score: number | null;
  available_components: number;
  coverage_pct: number;
  index_trend_signal: string;
  advance_ratio_pct: number | null;
  limit_up_count: number;
  limit_down_count: number;
  limit_coverage_pct: number | null;
  component_scores: Record<string, number | null>;
  explanation: string;
}

export interface SectorRotationItem {
  sector_id: string;
  sector_name: string;
  sector_type: string;
  latest_trade_date: string | null;
  latest_close: string | null;
  return_1d_pct?: number | null;
  return_5d_pct: number | null;
  return_10d_pct?: number | null;
  return_20d_pct: number | null;
  rs_5d_pct?: number | null;
  rs_20d_pct?: number | null;
  turnover_ratio_5d?: number | null;
  rank_5d?: number | null;
  rank_20d?: number | null;
  rank_change?: number | null;
  rotation_stage?: string;
  member_count: number | null;
  turnover_share_pct?: number | null;
}

export interface IndexRegimeItem {
  index_id: string;
  requested_trade_date: string;
  asof: string;
  latest_trade_date: string | null;
  observed_bars: number;
  latest_close: number | null;
  return_5d_pct: number | null;
  return_20d_pct: number | null;
  sma20: number | null;
  sma60: number | null;
  annualized_volatility_20d_pct: number | null;
  max_drawdown_60d_pct: number | null;
  trend_signal: string;
}

export interface StyleDivergence {
  large_cap_index_id: string;
  growth_index_id: string;
  growth_vs_large_5d_pct: number | null;
  growth_vs_large_20d_pct: number | null;
  style_bias: string;
}

export interface IndicesOverview {
  trade_date: string;
  asof: string;
  bullish_count: number;
  mixed_count: number;
  bearish_count: number;
  unavailable_count: number;
  style_divergence: StyleDivergence;
  items: IndexRegimeItem[];
}

export interface SentimentTrendPoint {
  trade_date: string;
  observed_count: number;
  advancers: number;
  decliners: number;
  unchanged: number;
  advance_ratio_pct: number | null;
  median_return_pct: number | null;
  total_turnover: string | null;
  up_5pct_count: number;
  down_5pct_count: number;
  net_strong_count: number;
  limit_up_proxy_count?: number;
  limit_down_proxy_count?: number;
  big_drawdown_count?: number;
  volume_ratio_5d?: number | null;
  volume_ratio_20d?: number | null;
  prev_limit_up_premium_pct?: number | null;
}

export interface SentimentTrend {
  trade_date: string;
  asof: string;
  lookback_sessions: number;
  sessions_count: number;
  strong_breadth_sessions: number;
  weak_breadth_sessions: number;
  latest_advance_ratio_pct: number | null;
  latest_net_strong_count: number | null;
  items: SentimentTrendPoint[];
}

export interface TechnicalCandidate {
  instrument_id: string;
  name: string;
  exchange: string;
  board: string;
  security_status: string;
  trade_date: string;
  close: number;
  history_bars: number;
  quality_status: string;
  return_5d_pct: number | null;
  return_20d_pct: number | null;
  sma20: number | null;
  sma60: number | null;
  rsi14: number | null;
  relative_volume20: number | null;
  atr14_pct: number | null;
  score: number | null;
  reasons: string[];
  risk_flags: string[];
}

export interface TechnicalScreen {
  trade_date: string;
  asof: string;
  observed_instruments: number;
  eligible_instruments: number;
  excluded_instruments: number;
  lookback_sessions: number;
  universe_instruments: number;
  universe_classification_coverage_pct: number | null;
  universe_data_warnings: string[];
  universe_basis: string;
  items: TechnicalCandidate[];
}

export interface TechnicalIndicatorPoint {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  turnover: number | null;
  change_pct: number | null;
  ma5: number | null;
  ma10: number | null;
  ma20: number | null;
  ma60: number | null;
  macd_dif: number | null;
  macd_dea: number | null;
  macd_hist: number | null;
  rsi14: number | null;
  kdj_k: number | null;
  kdj_d: number | null;
  kdj_j: number | null;
  boll_upper: number | null;
  boll_mid: number | null;
  boll_lower: number | null;
  boll_bandwidth_pct: number | null;
  atr14: number | null;
  atr14_pct: number | null;
  vol_ma5: number | null;
  vol_ma20: number | null;
  volume_ratio_20: number | null;
}

export interface TechnicalSignal {
  code: string;
  name: string;
  category: string;
  direction: "bullish" | "bearish" | "neutral" | string;
  evidence: Record<string, number | string | boolean>;
}

export interface PriceLevel {
  kind: "support" | "resistance" | string;
  price: number;
  distance_pct: number;
  basis: string;
  reference_date: string | null;
}

export interface RelativeStrength {
  benchmark_index_id: string | null;
  available: boolean;
  aligned_sessions: number;
  rs_5d_pct: number | null;
  rs_20d_pct: number | null;
  rs_60d_pct: number | null;
  unavailable_reason: string | null;
}

export interface MagpieStatus {
  enabled: boolean;
  base_url: string;
  default_model: string | null;
  has_api_key: boolean;
  reachable: boolean | null;
  models: string[];
  error: string | null;
  prompt_templates: string[];
}

export interface MagpiePromptTemplate {
  review_type: string;
  name: string;
  source: string;
  content: string;
}

export interface MagpieReviewResult {
  review_type: string;
  trade_date: string;
  asof: string;
  model: string;
  prompt_name: string;
  prompt_source: string;
  saved_filename: string;
  saved_path: string;
  markdown_content: string;
  usage: Record<string, unknown>;
  context_summary: Record<string, unknown>;
}

export interface DailyReportFile {
  filename: string;
  trade_date: string;
  size_bytes: number;
  modified_at: string;
}

export interface DailyReportContent {
  filename: string;
  markdown_content: string;
}

export interface ResearchEvidenceItem {
  evidence_id: string;
  source_module: string;
  metric: string;
  value: string;
  asof: string;
  note: string;
}

export interface AgentOpinionItem {
  role_id: string;
  role_name: string;
  stance: string;
  confidence: string;
  summary: string;
  key_points: string[];
  evidence_ids: string[];
}

export interface MultiAgentResearchReport {
  report_id: string;
  instrument_id: string;
  instrument_name: string | null;
  trade_date: string;
  asof: string;
  benchmark_index_id: string | null;
  mode: string;
  overall_stance: string;
  conviction_score: number;
  executive_summary: string;
  analyst_opinions: AgentOpinionItem[];
  debate: {
    bull_thesis: string[];
    bear_thesis: string[];
    bull_evidence_ids: string[];
    bear_evidence_ids: string[];
    balance_assessment: string;
  };
  risk_review: {
    risk_level: string;
    risk_flags: string[];
    position_guidance: string;
    blocking_issues: string[];
    evidence_ids: string[];
  };
  evidence: ResearchEvidenceItem[];
  audit: {
    passed: boolean;
    total_evidence_items: number;
    cited_evidence_ids: number;
    dangling_citations: string[];
    numeric_integrity: string;
  };
  markdown_report: string;
  warnings: string[];
  disclaimer: string;
}

export interface MarketScanCandidate {
  instrument_id: string;
  name: string;
  exchange: string;
  trade_date: string;
  close: number;
  change_pct: number | null;
  observed_bars: number;
  return_5d_pct: number | null;
  return_20d_pct: number | null;
  rs_20d_pct: number | null;
  ma20: number | null;
  ma60: number | null;
  rsi14: number | null;
  macd_dif: number | null;
  kdj_k: number | null;
  volume_ratio_20: number | null;
  atr14_pct: number | null;
  score: number;
  signals: string[];
  signal_codes: string[];
  risk_flags: string[];
}

export interface MarketScanResult {
  trade_date: string;
  asof: string;
  preset: string | null;
  benchmark_index_id: string | null;
  total_scanned: number;
  eligible_count: number;
  matched_count: number;
  excluded_st_count: number;
  insufficient_history_count: number;
  ambiguous_keys: number;
  items: MarketScanCandidate[];
  warnings: string[];
  disclaimer: string;
}

export interface TechnicalAnalysisResult {
  instrument_id: string;
  instrument_name: string | null;
  exchange: string | null;
  source: string | null;
  requested_trade_date: string;
  latest_trade_date: string | null;
  asof: string;
  lookback_sessions: number;
  observed_bars: number;
  ambiguous_keys: number;
  data_quality: string;
  latest: TechnicalIndicatorPoint | null;
  return_5d_pct: number | null;
  return_20d_pct: number | null;
  return_60d_pct: number | null;
  relative_strength: RelativeStrength;
  signals: TechnicalSignal[];
  support_levels: PriceLevel[];
  resistance_levels: PriceLevel[];
  series: TechnicalIndicatorPoint[];
  warnings: string[];
  disclaimer: string;
}

export interface DailyReview {
  warnings: string[];
  breadth: MarketBreadth;
  activity: MarketActivity;
  turnover_expansion: TurnoverExpansion;
  limits: MarketLimits;
  ladder: LimitLadder;
  regime: MarketRegime;
  index: {
    trend_signal: string;
    latest_trade_date: string | null;
    observed_bars: number;
  };
}

export interface DailyReviewSnapshotItem {
  snapshot_id: string;
  trade_date: string;
  asof: string;
  index_id: string;
  created_at: string;
}

export interface FundamentalSnapshotResult {
  instrument_id: string;
  source: string;
  asof: string;
  report_count: number;
  ambiguous_keys: number;
  latest_income_period: string | null;
  report_age_days: number | null;
  data_quality: string;
  quality_profile: string;
  quality_flags: string[];
  revenue_ttm: string | null;
  revenue_yoy_pct: string | null;
  parent_net_profit_ttm: string | null;
  parent_net_profit_yoy_pct: string | null;
  operating_cash_flow_ttm: string | null;
  cashflow_to_profit_ratio: string | null;
  total_assets: string | null;
  total_liabilities: string | null;
  parent_equity: string | null;
  debt_to_asset_pct: string | null;
  roe_pct: string | null;
  gross_margin_pct: string | null;
  net_margin_pct: string | null;
  warnings: string[];
}

export type WatchlistTier = "leader" | "pullback" | "holding" | "blacklist";

export interface WatchlistItem {
  item_id: string;
  tier: WatchlistTier;
  instrument_id: string;
  notes: string | null;
  added_at: string;
  updated_at: string;
}

export interface LiveQuoteItem {
  instrument_id: string;
  name: string;
  price: number;
  prev_close: number;
  pct_change: number;
  turnover_yi: number | null;
  quote_time: string;
}

export interface SyncJobLogItem {
  job_id: string;
  job_type: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  summary: Record<string, unknown> | null;
  error_message: string | null;
}

export interface WorkbenchHealth {
  meta_sqlite: {
    path: string;
    exists?: boolean;
    journal_mode: string | null;
    row_counts: Record<string, number>;
  };
  duckdb_exists: boolean;
  duckdb_path: string;
}

async function parseErrorMessage(response: Response): Promise<string> {
  const raw = await response.text();
  let detail = raw;
  try {
    const parsed = JSON.parse(raw) as { detail?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail.trim()) {
      detail = parsed.detail.trim();
    }
  } catch {
    // keep raw text fallback
  }
  if (detail === "Storage is not initialized.") {
    return "本地数据库尚未初始化，请先点击「初始化存储」。";
  }
  return `HTTP ${response.status}: ${detail.slice(0, 240)}`;
}

async function requestJson<T>(
  method: "GET" | "POST" | "DELETE",
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  timeoutMs = 20_000,
): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(new DOMException("请求超时", "TimeoutError")), timeoutMs);
  const onExternalAbort = () => controller.abort(signal?.reason);
  if (signal) {
    if (signal.aborted) {
      window.clearTimeout(timer);
      controller.abort(signal.reason);
    } else {
      signal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  try {
    const response = await fetch(path, {
      method,
      headers:
        body !== undefined
          ? { Accept: "application/json", "Content-Type": "application/json" }
          : { Accept: "application/json" },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as T;
  } catch (err) {
    if (err instanceof DOMException && err.name === "TimeoutError") {
      throw new Error(`请求超时（>${Math.round(timeoutMs / 1000)}s），请检查服务或网络后重试。`);
    }
    if (signal?.aborted) {
      const abortErr = new Error("请求已取消");
      abortErr.name = "AbortError";
      throw abortErr;
    }
    if (controller.signal.aborted && controller.signal.reason instanceof DOMException && controller.signal.reason.name === "TimeoutError") {
      throw new Error(`请求超时（>${Math.round(timeoutMs / 1000)}s），请检查服务或网络后重试。`);
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", onExternalAbort);
  }
}

export function getJson<T>(path: string, signal?: AbortSignal, timeoutMs = 20_000): Promise<T> {
  return requestJson<T>("GET", path, undefined, signal, timeoutMs);
}

export function postJson<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
  timeoutMs = 120_000,
): Promise<T> {
  return requestJson<T>("POST", path, body, signal, timeoutMs);
}

export function deleteJson<T>(path: string, signal?: AbortSignal, timeoutMs = 20_000): Promise<T> {
  return requestJson<T>("DELETE", path, undefined, signal, timeoutMs);
}
