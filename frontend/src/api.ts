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

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail.slice(0, 240)}`);
  }
  return (await response.json()) as T;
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

export interface PaperAccount {
  account_id: string;
  name: string;
  initial_cash: string;
  cash: string;
  realized_pnl_total: string;
  total_fees_paid: string;
  max_single_position_pct: string;
  max_total_exposure_pct: string;
  created_at: string;
  updated_at: string;
}

export interface PaperPosition {
  instrument_id: string;
  quantity: number;
  avg_cost: string;
  market_price: string;
  price_source: string;
  market_value: string;
  unrealized_pnl: string;
  unrealized_pnl_pct: string | null;
  weight_pct: string | null;
  last_buy_date: string | null;
}

export interface PaperOrder {
  order_id: string;
  account_id: string;
  trade_date: string;
  instrument_id: string;
  side: string;
  quantity: number;
  price: string;
  status: string;
  reason: string | null;
  gross_notional: string;
  commission: string;
  stamp_tax: string;
  transfer_fee: string;
  total_fees: string;
  realized_pnl: string | null;
  strategy_ref: string | null;
  notes: string | null;
  created_at: string;
}

export interface PaperAccountSummary {
  account: PaperAccount;
  market_value: string;
  total_equity: string;
  total_return_pct: string | null;
  exposure_pct: string | null;
  filled_orders: number;
  rejected_orders: number;
  positions: PaperPosition[];
  warnings: string[];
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

export interface ChartSample {
  sample_id: string;
  instrument_id: string | null;
  trade_date: string | null;
  timeframe: string;
  label: "preferred" | "rejected" | "neutral";
  original_filename: string;
  content_type: string;
  image_sha256: string;
  file_size_bytes: number;
  notes: string | null;
  tags: string[];
  created_at: string;
  updated_at: string;
  image_url: string;
}

export interface ChartSampleList {
  items: ChartSample[];
  count: number;
}

export interface SimilarPatternMatch {
  instrument_id: string;
  name: string;
  exchange: string;
  start_date: string;
  end_date: string;
  similarity_pct: number;
}

export interface PatternPreferenceScanResult {
  trade_date: string;
  asof: string;
  window_sessions: number;
  profile: {
    total_samples: number;
    preferred_samples: number;
    rejected_samples: number;
    neutral_samples: number;
    usable_preferred_signatures: number;
    usable_rejected_signatures: number;
    unusable_sample_ids: string[];
  };
  candidates_scanned: number;
  matches: Array<{
    instrument_id: string;
    name: string;
    exchange: string;
    start_date: string;
    end_date: string;
    best_preferred_similarity_pct: number | null;
    best_preferred_sample_id: string | null;
    best_rejected_similarity_pct: number | null;
    best_rejected_sample_id: string | null;
    preference_score: number;
  }>;
  warnings: string[];
  limitations: string[];
}

export interface SimilarPatternResult {
  sample_id: string;
  sample_label: "preferred" | "rejected" | "neutral";
  sample_instrument_id: string;
  sample_trade_date: string;
  asof: string;
  window_sessions: number;
  candidates_scanned: number;
  method: string;
  limitations: string[];
  matches: SimilarPatternMatch[];
}


export async function postJson<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail.slice(0, 240)}`);
  }
  return (await response.json()) as T;
}

export async function patchJson<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    method: "PATCH",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail.slice(0, 240)}`);
  }
  return (await response.json()) as T;
}

export async function putJson<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    method: "PUT",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail.slice(0, 240)}`);
  }
  return (await response.json()) as T;
}

export async function deleteJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method: "DELETE",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail.slice(0, 240)}`);
  }
  return (await response.json()) as T;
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

export interface TradePlaybookItem {
  playbook_id: string;
  trade_date: string;
  instrument_id: string;
  thesis: string;
  entry_trigger: string | null;
  stop_loss: string | null;
  target_price: string | null;
  invalidation_rule: string | null;
  status: "planned" | "triggered" | "executed" | "cancelled";
  created_at: string;
  updated_at: string;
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
    journal_mode: string;
    row_counts: Record<string, number>;
  };
  duckdb_exists: boolean;
  duckdb_path: string;
}

export interface PositionSizeResult {
  instrument_id: string;
  is_star_market: boolean;
  total_equity: string;
  risk_pct: string;
  risk_budget: string;
  entry_price: string;
  stop_loss_price: string;
  stop_distance: string;
  target_price: string | null;
  reward_risk_ratio: string | null;
  recommended_shares: number;
  position_notional: string;
  position_weight_pct: string;
  estimated_max_loss: string;
  capped_by_position_limit: boolean;
  warnings: string[];
}

export interface JournalOrderTag {
  strategy_tag: string | null;
  discipline_tag: string | null;
  emotion_tag: string | null;
  notes: string | null;
  updated_at: string;
}

export interface JournalAttributionBucket {
  label: string;
  trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  total_pnl: number;
  profit_factor: number | null;
}

export interface JournalAttributionResult {
  closed_trades: number;
  by_strategy: JournalAttributionBucket[];
  by_discipline: JournalAttributionBucket[];
}


export interface BacktestMetrics {
  order_count: number;
  filled_order_count: number;
  unfilled_order_count: number;
  rejected_order_count: number;
  fill_rate_pct: string | null;
  total_fees: string;
  final_equity: string | null;
  total_return_pct: string | null;
  max_drawdown_pct: string | null;
  annualized_return_pct: string | null;
  annualized_volatility_pct: string | null;
  sharpe_ratio: string | null;
  calmar_ratio: string | null;
  stale_position_days: number;
  unpriced_position_days: number;
}

export interface BacktestBenchmarkComparison {
  index_id: string;
  observation_count: number;
  benchmark_total_return_pct: string | null;
  benchmark_annualized_return_pct: string | null;
  excess_return_pct: string | null;
  beta: string | null;
  tracking_error_pct: string | null;
  information_ratio: string | null;
  available: boolean;
  unavailable_reason: string | null;
}

export interface BacktestExitAttribution {
  signal_reason: string | null;
  sell_order_count: number;
  filled_exit_count: number;
  unfilled_exit_count: number;
  rejected_exit_count: number;
  profitable_exit_count: number;
  losing_exit_count: number;
  total_realized_pnl: string;
  total_exit_fees: string;
  win_rate_pct: string | null;
  average_realized_pnl: string | null;
}

export interface BacktestTrade {
  signal_date: string;
  execution_date: string;
  instrument_id: string;
  side: string;
  status: string;
  reason: string;
  signal_reason: string | null;
  filled_quantity: number;
  fill_price: string | null;
  gross_notional: string;
  commission: string;
  stamp_tax: string;
  transfer_fee: string;
  total_fees: string;
  cash_delta: string;
  realized_pnl: string | null;
}

export interface TechnicalMomentumBacktestResult {
  strategy_name: string;
  data_asof: string;
  start_date: string;
  end_date: string;
  session_count: number;
  screen_count: number;
  selected_signal_count: number;
  candidate_signal_count: number;
  coverage: Record<string, number>;
  metrics: BacktestMetrics;
  benchmark_comparison: BacktestBenchmarkComparison;
  exit_attribution: BacktestExitAttribution[];
  trades: BacktestTrade[];
  equity_curve: Array<{
    trade_date: string;
    cash: string;
    market_value: string | null;
    equity: string | null;
    stale_position_count: number;
    unpriced_position_count: number;
  }>;
  warnings: string[];
  assumptions: string[];
}

export interface CostSensitivityScenario {
  name: string;
  commission_rate: string;
  minimum_commission: string;
  stamp_tax_rate: string;
  transfer_fee_rate: string;
  slippage_bps: string;
  metrics: BacktestMetrics;
  delta_total_return_pct: string | null;
  delta_total_fees: string;
}

export interface CostSensitivityResult {
  data_asof: string;
  start_date: string;
  end_date: string;
  baseline: CostSensitivityScenario;
  scenarios: CostSensitivityScenario[];
  assumptions: string[];
}


export interface WalkForwardFold {
  fold_number: number;
  train_start: string;
  train_end: string;
  test_start: string;
  test_end: string;
  session_count: number;
  screen_count: number;
  candidate_signal_count: number;
  metrics: BacktestMetrics;
  benchmark_comparison: BacktestBenchmarkComparison;
  exit_attribution: BacktestExitAttribution[];
}

export interface WalkForwardBacktestResult {
  data_asof: string;
  fold_count: number;
  folds: WalkForwardFold[];
  stitched_equity_curve: Array<{
    trade_date: string;
    fold_number: number;
    equity_index: string | null;
  }>;
  stitched_total_return_pct: string | null;
  stitched_max_drawdown_pct: string | null;
  assumptions: string[];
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
