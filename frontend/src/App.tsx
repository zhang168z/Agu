import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import type { EChartsOption } from "echarts";
import ReactECharts from "echarts-for-react";
import { resolveAsofValue, type AsofMode } from "./asof";
import { WorkbenchNav, type WorkbenchModule } from "./components/WorkbenchNav";
import {
  getJson,
  postJson,
  type LimitLadder,
  type MarketActivity,
  type MarketBreadth,
  type MarketDataSummary,
  type MarketLimits,
  type MarketRegime,
  type SectorRotationItem,
  type TurnoverExpansion,
  type TechnicalScreen,
  type DailyReview,
  type ChartSample,
  type ChartSampleList,
  type SimilarPatternResult,
  type PatternPreferenceScanResult,
  type TechnicalMomentumBacktestResult,
  type CostSensitivityResult,
  type WalkForwardBacktestResult,
  type FundamentalSnapshotResult,
  type TechnicalAnalysisResult,
  type IndicesOverview,
  type SentimentTrend,
  type MarketScanResult,
  type MultiAgentResearchReport,
  type PaperAccount,
  type PaperAccountSummary,
  type PaperOrder,
  type DailyReportFile,
  type DailyReportContent,
  type MagpieStatus,
  type MagpiePromptTemplate,
  type MagpieReviewResult,
} from "./api";

interface DashboardData {
  summary: MarketDataSummary | null;
  breadth: MarketBreadth | null;
  activity: MarketActivity | null;
  expansion: TurnoverExpansion | null;
  limits: MarketLimits | null;
  ladder: LimitLadder | null;
  regime: MarketRegime | null;
  sectors: SectorRotationItem[];
  indicesOverview: IndicesOverview | null;
  sentimentTrend: SentimentTrend | null;
  technical: TechnicalScreen | null;
  reviewWarnings: string[];
  samples: ChartSample[];
}

const emptyData: DashboardData = {
  summary: null,
  breadth: null,
  activity: null,
  expansion: null,
  limits: null,
  ladder: null,
  regime: null,
  sectors: [],
  indicesOverview: null,
  sentimentTrend: null,
  technical: null,
  reviewWarnings: [],
  samples: [],
};

function shanghaiToday(): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
}

function formatNumber(value: number | null | undefined, digits = 1): string {
  return value == null ? "—" : value.toLocaleString("zh-CN", {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  });
}

function monthsBefore(dateValue: string, months: number): string {
  const value = new Date(`${dateValue}T12:00:00`);
  value.setMonth(value.getMonth() - months);
  return value.toISOString().slice(0, 10);
}

function formatPercentText(value: string | null | undefined): string {
  if (value == null) return "—";
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(2)}%` : "—";
}

function formatDecimalText(value: string | null | undefined, digits = 3): string {
  if (value == null) return "—";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : "—";
}

function downloadCsv(
  filename: string,
  headers: string[],
  rows: Array<Array<string | number | null | undefined>>,
): void {
  const encode = (value: string | number | null | undefined) => {
    let text = value == null ? "" : String(value);
    const numeric = typeof value === "number" || /^-?\d+(\.\d+)?$/.test(text);
    if (!numeric && /^\s*[=+\-@]/.test(text)) {
      text = `'${text}`;
    }
    return `"${text.replaceAll('"', '""')}"`;
  };
  const csv = [
    headers.map(encode).join(","),
    ...rows.map((row) => row.map(encode).join(",")),
  ].join("\r\n");
  const blob = new Blob([`\uFEFF${csv}`], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function formatMoney(value: string | null | undefined): string {
  if (value == null) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  if (Math.abs(number) >= 100_000_000) return `${(number / 100_000_000).toFixed(2)} 亿`;
  if (Math.abs(number) >= 10_000) return `${(number / 10_000).toFixed(2)} 万`;
  return number.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}

function fundamentalFlagLabel(flag: string): string {
  const labels: Record<string, string> = {
    non_positive_ttm_parent_profit: "TTM 归母净利润非正",
    non_positive_parent_equity: "归母权益非正",
    high_debt_to_asset_ratio: "资产负债率高于 70%",
    negative_operating_cash_flow_with_positive_profit: "盈利但经营现金流为负",
    weak_operating_cash_flow_conversion: "经营现金流/净利润低于 0.5",
    material_revenue_contraction: "TTM 营收同比下降超过 10%",
    material_profit_contraction: "TTM 归母净利润同比下降超过 10%",
    stale_financial_reports: "财报期距查询时点超过 180 天",
  };
  return labels[flag] ?? flag;
}

function fundamentalProfileLabel(profile: string): string {
  const labels: Record<string, string> = {
    insufficient_data: "数据不足",
    stale_data: "报告过期",
    limited_data: "数据不完整",
    no_rule_flags: "未触发规则风险项",
    watch: "存在关注项",
    multiple_flags: "多项风险提示",
  };
  return labels[profile] ?? profile;
}

function Metric({
  label,
  value,
  detail,
  tone = "normal",
}: {
  label: string;
  value: string;
  detail?: string;
  tone?: "normal" | "positive" | "negative";
}) {
  return (
    <article className="metric-card">
      <div className="metric-label">{label}</div>
      <div className={`metric-value ${tone}`}>{value}</div>
      {detail && <div className="metric-detail">{detail}</div>}
    </article>
  );
}

function Panel({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="panel">
      <div className="panel-heading">
        <h2>{title}</h2>
        {hint && <span>{hint}</span>}
      </div>
      {children}
    </section>
  );
}

export default function App() {
  const [activeModule, setActiveModule] = useState<WorkbenchModule>("overview");
  const [tradeDate, setTradeDate] = useState(shanghaiToday);
  const [asofMode, setAsofMode] = useState<AsofMode>("latest");
  const [asofDate, setAsofDate] = useState(shanghaiToday);
  const [asofTime, setAsofTime] = useState("15:30");
  const [autoLandedNotice, setAutoLandedNotice] = useState("");
  const [initialized, setInitialized] = useState(false);
  const refreshAbortRef = useRef<AbortController | null>(null);
  const [indexId, setIndexId] = useState("000001.SH");
  const [data, setData] = useState<DashboardData>(emptyData);
  const [errors, setErrors] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [snapshotBusy, setSnapshotBusy] = useState(false);
  const [snapshotMessage, setSnapshotMessage] = useState("");
  const [sampleFile, setSampleFile] = useState<File | null>(null);
  const [sampleLabel, setSampleLabel] = useState<"preferred" | "rejected" | "neutral">("preferred");
  const [sampleInstrumentId, setSampleInstrumentId] = useState("");
  const [sampleDate, setSampleDate] = useState("");
  const [sampleNotes, setSampleNotes] = useState("");
  const [sampleTags, setSampleTags] = useState("");
  const [sampleBusy, setSampleBusy] = useState(false);
  const [sampleMessage, setSampleMessage] = useState("");
  const [patternResults, setPatternResults] = useState<Record<string, SimilarPatternResult>>({});
  const [patternBusyId, setPatternBusyId] = useState<string | null>(null);
  const [prefScanBusy, setPrefScanBusy] = useState(false);
  const [prefScanResult, setPrefScanResult] = useState<PatternPreferenceScanResult | null>(null);
  const [prefScanError, setPrefScanError] = useState("");
  const [fundamentalInstrumentId, setFundamentalInstrumentId] = useState("");
  const [fundamentalSource, setFundamentalSource] = useState("");
  const [fundamentalBusy, setFundamentalBusy] = useState(false);
  const [fundamentalResult, setFundamentalResult] = useState<FundamentalSnapshotResult | null>(null);
  const [fundamentalError, setFundamentalError] = useState("");
  const [taInstrumentId, setTaInstrumentId] = useState("600519.SH");
  const [taBenchmarkId, setTaBenchmarkId] = useState("000300.SH");
  const [taLookback, setTaLookback] = useState("120");
  const [taSubchart, setTaSubchart] = useState<"MACD" | "KDJ">("MACD");
  const [taShowBoll, setTaShowBoll] = useState(false);
  const [taBusy, setTaBusy] = useState(false);
  const [taResult, setTaResult] = useState<TechnicalAnalysisResult | null>(null);
  const [taError, setTaError] = useState("");
  const [taUsedAsof, setTaUsedAsof] = useState("");
  const [backtestStartDate, setBacktestStartDate] = useState(() => monthsBefore(shanghaiToday(), 12));
  const [backtestEndDate, setBacktestEndDate] = useState(shanghaiToday);
  const [backtestInitialCash, setBacktestInitialCash] = useState("1000000");
  const [backtestIndexId, setBacktestIndexId] = useState("000300.SH");
  const [backtestExchanges, setBacktestExchanges] = useState<string[]>([]);
  const [backtestBusy, setBacktestBusy] = useState(false);
  const [backtestResult, setBacktestResult] = useState<TechnicalMomentumBacktestResult | null>(null);
  const [backtestError, setBacktestError] = useState("");
  const [costSensitivityBusy, setCostSensitivityBusy] = useState(false);
  const [costSensitivityResult, setCostSensitivityResult] = useState<CostSensitivityResult | null>(null);
  const [costSensitivityError, setCostSensitivityError] = useState("");
  const [walkForwardTrainSessions, setWalkForwardTrainSessions] = useState("120");
  const [walkForwardTestSessions, setWalkForwardTestSessions] = useState("20");
  const [walkForwardStepSessions, setWalkForwardStepSessions] = useState("20");
  const [walkForwardBusy, setWalkForwardBusy] = useState(false);
  const [walkForwardResult, setWalkForwardResult] = useState<WalkForwardBacktestResult | null>(null);
  const [walkForwardError, setWalkForwardError] = useState("");
  const [sectorSortBy, setSectorSortBy] = useState("return_5d_pct");
  const [scanPreset, setScanPreset] = useState("");
  const [scanMinRet20, setScanMinRet20] = useState("");
  const [scanMaxRsi, setScanMaxRsi] = useState("");
  const [scanMinVolRatio, setScanMinVolRatio] = useState("");
  const [scanSortBy, setScanSortBy] = useState("score");
  const [scanExcludeSt, setScanExcludeSt] = useState(true);
  const [scanBusy, setScanBusy] = useState(false);
  const [scanResult, setScanResult] = useState<MarketScanResult | null>(null);
  const [scanError, setScanError] = useState("");
  const [agentInstrumentId, setAgentInstrumentId] = useState("600519.SH");
  const [agentBenchmarkId, setAgentBenchmarkId] = useState("000300.SH");
  const [agentFundamentalSource, setAgentFundamentalSource] = useState("");
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentReport, setAgentReport] = useState<MultiAgentResearchReport | null>(null);
  const [agentError, setAgentError] = useState("");
  const [paperAccounts, setPaperAccounts] = useState<PaperAccount[]>([]);
  const [paperSelectedId, setPaperSelectedId] = useState("");
  const [paperSummary, setPaperSummary] = useState<PaperAccountSummary | null>(null);
  const [paperOrders, setPaperOrders] = useState<PaperOrder[]>([]);
  const [paperNewName, setPaperNewName] = useState("主研究模拟账户");
  const [paperNewCash, setPaperNewCash] = useState("1000000");
  const [paperOrderInst, setPaperOrderInst] = useState("600519.SH");
  const [paperOrderSide, setPaperOrderSide] = useState<"buy" | "sell">("buy");
  const [paperOrderQty, setPaperOrderQty] = useState("100");
  const [paperOrderPrice, setPaperOrderPrice] = useState("1500");
  const [paperOrderNotes, setPaperOrderNotes] = useState("");
  const [paperMessage, setPaperMessage] = useState("");
  const [paperBusy, setPaperBusy] = useState(false);
  const [dailyReports, setDailyReports] = useState<DailyReportFile[]>([]);
  const [selectedDailyReport, setSelectedDailyReport] = useState<DailyReportContent | null>(null);
  const [dailyOpsBusy, setDailyOpsBusy] = useState(false);
  const [dailyOpsMessage, setDailyOpsMessage] = useState("");
  const [magpieUrl, setMagpieUrl] = useState("http://127.0.0.1:3425/v1");
  const [magpieModels, setMagpieModels] = useState<string[]>([]);
  const [magpieModel, setMagpieModel] = useState("");
  const [magpieReviewType, setMagpieReviewType] = useState<"daily_market" | "stock_deep">("daily_market");
  const [magpieInst, setMagpieInst] = useState("600519.SH");
  const [magpieCustom, setMagpieCustom] = useState("");
  const [magpiePrompts, setMagpiePrompts] = useState<MagpiePromptTemplate[]>([]);
  const [magpieResult, setMagpieResult] = useState<MagpieReviewResult | null>(null);
  const [magpieMessage, setMagpieMessage] = useState("");
  const [magpieBusy, setMagpieBusy] = useState(false);

  const selectInstrument = useCallback((instrumentId: string) => {
    const clean = instrumentId.trim().toUpperCase();
    if (!clean) return;
    setTaInstrumentId(clean);
    setFundamentalInstrumentId(clean);
    setAgentInstrumentId(clean);
    setPaperOrderInst(clean);
    setMagpieInst(clean);
    setActiveModule("stock");
  }, []);
  void selectInstrument;

  const resolveAsof = useCallback(
    (): string => resolveAsofValue(asofMode, asofDate, asofTime),
    [asofMode, asofDate, asofTime],
  );

  // One-shot mount effect: auto-land on latest available trade date and hydrate summary defaults.
  useEffect(() => {
    const controller = new AbortController();
    const initialTradeDate = tradeDate;
    void (async () => {
      try {
        const summaryData = await getJson<MarketDataSummary>(
          "/api/v1/market-data/summary",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setData((prev) => ({ ...prev, summary: summaryData }));
        if (summaryData.calendar_exchanges) {
          setBacktestExchanges(summaryData.calendar_exchanges);
        }
        if (summaryData.financial_sources?.length === 1) {
          setFundamentalSource(summaryData.financial_sources[0]);
        }
        const latestTradeDate = summaryData.latest_trade_date ?? summaryData.daily_bars_end ?? null;
        if (latestTradeDate && latestTradeDate !== initialTradeDate) {
          setTradeDate(latestTradeDate);
          setAsofDate(latestTradeDate);
          setAutoLandedNotice(
            `当前交易日（${initialTradeDate}）暂无行情，已自动定位至最新可用交易日 ${latestTradeDate}。`,
          );
        }
      } catch (err) {
        if ((err as Error)?.name === "AbortError") return;
        setErrors([`存储概览：${err instanceof Error ? err.message : "请求失败"}`]);
      } finally {
        if (!controller.signal.aborted) {
          setInitialized(true);
        }
      }
    })();
    return () => {
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const refresh = useCallback(async () => {
    refreshAbortRef.current?.abort();
    const controller = new AbortController();
    refreshAbortRef.current = controller;
    const { signal } = controller;

    setLoading(true);
    setErrors([]);
    let summaryData: MarketDataSummary | null = null;
    const failures: string[] = [];
    try {
      summaryData = await getJson<MarketDataSummary>("/api/v1/market-data/summary", signal);
      if (summaryData.calendar_exchanges) {
        setBacktestExchanges((prev) => (prev.length > 0 ? prev : summaryData!.calendar_exchanges ?? []));
      }
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      failures.push(`存储概览：${err instanceof Error ? err.message : "请求失败"}`);
    }
    if (signal.aborted) return;

    const asof = resolveAsof();
    const requests = await Promise.allSettled([
      getJson<DailyReview>(`/api/v1/market-data/daily-review?index_id=${encodeURIComponent(indexId)}&trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`, signal),
      getJson<{ items: SectorRotationItem[] }>(`/api/v1/market-data/sectors/rotation?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&limit=20&sort_by=${encodeURIComponent(sectorSortBy)}`, signal),
      getJson<TechnicalScreen>(`/api/v1/market-data/screening/technical?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&limit=50&lookback_sessions=120${asofMode === "latest" ? "&allow_late_snapshot=true" : ""}`, signal),
      getJson<ChartSampleList>("/api/v1/patterns/samples?limit=50", signal),
      getJson<IndicesOverview>(`/api/v1/market-data/indices/overview?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`, signal),
      getJson<SentimentTrend>(`/api/v1/market-data/sentiment/trend?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&lookback_sessions=20`, signal),
    ]);
    if (signal.aborted) return;

    const next: DashboardData = { ...emptyData, summary: summaryData };
    const labels = ["每日综合复盘", "行业轮动", "技术初筛", "图形样本库", "多指数全景", "情绪趋势"];
    const assign = <T,>(index: number, setter: (value: T) => void) => {
      const result = requests[index];
      if (result.status === "fulfilled") setter(result.value as T);
      else {
        if ((result.reason as Error)?.name === "AbortError") return;
        failures.push(`${labels[index]}：${result.reason instanceof Error ? result.reason.message : "请求失败"}`);
      }
    };
    assign<DailyReview>(0, (value) => {
      next.breadth = value.breadth;
      next.activity = value.activity;
      next.expansion = value.turnover_expansion;
      next.limits = value.limits;
      next.ladder = value.ladder;
      next.regime = value.regime;
      next.reviewWarnings = value.warnings;
    });
    assign<{ items: SectorRotationItem[] }>(1, (value) => { next.sectors = value.items; });
    assign<TechnicalScreen>(2, (value) => { next.technical = value; });
    assign<ChartSampleList>(3, (value) => { next.samples = value.items; });
    assign<IndicesOverview>(4, (value) => { next.indicesOverview = value; });
    assign<SentimentTrend>(5, (value) => { next.sentimentTrend = value; });
    setData(next);
    setErrors(failures);
    setLoading(false);
  }, [tradeDate, indexId, sectorSortBy, asofMode, resolveAsof]);

  useEffect(() => {
    if (!initialized) return;
    void refresh();
    return () => {
      refreshAbortRef.current?.abort();
    };
  }, [initialized, refresh]);



  const saveDailyReview = useCallback(async () => {
    setSnapshotBusy(true);
    setSnapshotMessage("");
    const asof = resolveAsof();
    const query = `index_id=${encodeURIComponent(indexId)}&trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`;
    try {
      const report = await getJson<Record<string, unknown>>(
        `/api/v1/market-data/daily-review?${query}`,
      );
      const result = await postJson<{
        created: boolean;
        snapshot: { snapshot_id: string };
      }>("/api/v1/market-data/daily-review/snapshots", report);
      setSnapshotMessage(
        result.created
          ? `复盘已保存 · ${result.snapshot.snapshot_id.slice(0, 12)}`
          : "相同复盘已存在，无需重复保存。",
      );
    } catch (error) {
      setSnapshotMessage(
        error instanceof Error ? error.message : "保存复盘失败。",
      );
    } finally {
      setSnapshotBusy(false);
    }
  }, [tradeDate, indexId, resolveAsof]);

  const uploadSample = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!sampleFile) {
      setSampleMessage("请先选择一张 K 线图。");
      return;
    }
    setSampleBusy(true);
    setSampleMessage("");
    const body = new FormData();
    body.append("file", sampleFile);
    body.append("label", sampleLabel);
    body.append("timeframe", "daily");
    body.append("tags", JSON.stringify(sampleTags.split(",").map((tag) => tag.trim()).filter(Boolean)));
    if (sampleInstrumentId.trim()) body.append("instrument_id", sampleInstrumentId.trim());
    if (sampleDate) body.append("trade_date", sampleDate);
    if (sampleNotes.trim()) body.append("notes", sampleNotes.trim());
    try {
      const response = await fetch("/api/v1/patterns/samples", { method: "POST", body });
      if (!response.ok) throw new Error(`HTTP ${response.status}: ${(await response.text()).slice(0, 200)}`);
      const sample = (await response.json()) as ChartSample;
      setData((current) => ({ ...current, samples: [sample, ...current.samples] }));
      setSampleFile(null);
      setSampleNotes("");
      setSampleMessage("图形样本已保存在本地。");
    } catch (error) {
      setSampleMessage(error instanceof Error ? error.message : "上传失败。");
    } finally {
      setSampleBusy(false);
    }
  };

  const updateSampleLabel = async (
    sampleId: string,
    label: "preferred" | "rejected" | "neutral",
  ) => {
    try {
      const response = await fetch(`/api/v1/patterns/samples/${sampleId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const updated = (await response.json()) as ChartSample;
      setData((current) => ({
        ...current,
        samples: current.samples.map((sample) => sample.sample_id === sampleId ? updated : sample),
      }));
    } catch (error) {
      setSampleMessage(error instanceof Error ? error.message : "反馈更新失败。");
    }
  };


  const runPreferenceScan = async () => {
    setPrefScanBusy(true);
    setPrefScanError("");
    const effectiveAsof = resolveAsof();
    try {
      const result = await getJson<PatternPreferenceScanResult>(
        `/api/v1/patterns/preference-scan?trade_date=${tradeDate}&asof=${encodeURIComponent(effectiveAsof)}&limit=20`,
      );
      setPrefScanResult(result);
    } catch (error) {
      setPrefScanResult(null);
      setPrefScanError(error instanceof Error ? error.message : "偏好扫描失败。");
    } finally {
      setPrefScanBusy(false);
    }
  };

  const findSampleMatches = async (sample: ChartSample) => {
    if (!sample.instrument_id || !sample.trade_date) {
      setSampleMessage("相似形态检索需要样本关联股票代码和图表日期。");
      return;
    }
    setPatternBusyId(sample.sample_id);
    setSampleMessage("");
    const asof = resolveAsof();
    try {
      const response = await fetch(
        `/api/v1/patterns/samples/${sample.sample_id}/similar?asof=${encodeURIComponent(asof)}&lookback_sessions=120&limit=10`,
      );
      if (!response.ok) {
        const detail = await response.text();
        throw new Error(
          `相似形态检索失败（HTTP ${response.status}）：${detail.slice(0, 180)}`,
        );
      }
      const result = (await response.json()) as SimilarPatternResult;
      setPatternResults((current) => ({ ...current, [sample.sample_id]: result }));
    } catch (error) {
      setSampleMessage(error instanceof Error ? error.message : "相似形态检索失败。");
    } finally {
      setPatternBusyId(null);
    }
  };

  const buildBacktestRequest = () => ({
    start_date: backtestStartDate,
    end_date: backtestEndDate,
    data_asof: resolveAsof(),
    initial_cash: backtestInitialCash,
    benchmark_index_id: backtestIndexId,
    max_positions: 10,
    allocation_fraction: "0.10",
    cash_buffer_fraction: "0.05",
    minimum_score: 4,
    signal_frequency_sessions: 5,
    lookback_sessions: 120,
    screen_limit: 200,
    stop_loss_fraction: "0.08",
    trailing_stop_fraction: "0.15",
    max_holding_sessions: 60,
    trend_exit_sessions: 20,
    rebalance_every_screens: 4,
    lot_size: 100,
    exchanges: backtestExchanges,
    commission_rate: "0.0003",
    minimum_commission: "5",
    stamp_tax_rate: "0.0005",
    transfer_fee_rate: "0.00001",
    slippage_bps: "10",
  });

  const probeMagpie = async () => {
    setMagpieBusy(true);
    setMagpieMessage("");
    try {
      const [status, prompts] = await Promise.all([
        getJson<MagpieStatus>(`/api/v1/research/magpie/status?probe=true&base_url=${encodeURIComponent(magpieUrl)}`),
        getJson<MagpiePromptTemplate[]>("/api/v1/research/magpie/prompts"),
      ]);
      setMagpiePrompts(prompts);
      if (status.reachable) {
        setMagpieModels(status.models);
        if (!magpieModel && status.models.length > 0) setMagpieModel(status.models[0]);
        setMagpieMessage(`已连接 Magpie，发现 ${status.models.length} 个可用模型。`);
      } else {
        setMagpieMessage(`Magpie 暂不可达：${status.error ?? "请确认本地 Magpie 已启动"}`);
      }
    } catch (error) {
      setMagpieMessage(error instanceof Error ? error.message : "探测 Magpie 失败。");
    } finally {
      setMagpieBusy(false);
    }
  };

  const runMagpieLlmReview = async () => {
    setMagpieBusy(true);
    setMagpieMessage("");
    setMagpieResult(null);
    try {
      const result = await postJson<MagpieReviewResult>(
        "/api/v1/research/magpie/review",
        {
          trade_date: tradeDate,
          asof: resolveAsof(),
          review_type: magpieReviewType,
          model: magpieModel.trim() || null,
          instrument_id: magpieReviewType === "stock_deep" ? magpieInst.trim().toUpperCase() : null,
          custom_instructions: magpieCustom.trim() || null,
          base_url: magpieUrl.trim() || null,
        },
      );
      setMagpieResult(result);
      setMagpieMessage(`复盘完成（模型 ${result.model}），已保存为 ${result.saved_filename}`);
    } catch (error) {
      setMagpieMessage(error instanceof Error ? error.message : "大模型复盘失败。");
    } finally {
      setMagpieBusy(false);
    }
  };

  const loadDailyReports = useCallback(async () => {
    try {
      const items = await getJson<DailyReportFile[]>("/api/v1/research/daily-reports");
      setDailyReports(items);
    } catch {
      // keep silent when uninitialized
    }
  }, []);

  const generateDailyOpsReport = async () => {
    setDailyOpsBusy(true);
    setDailyOpsMessage("");
    try {
      const result = await postJson<DailyReportContent>(
        "/api/v1/research/daily-reports/generate",
        {
          trade_date: tradeDate,
          asof: resolveAsof(),
          top_n: 3,
        },
      );
      setSelectedDailyReport(result);
      setDailyOpsMessage(`已生成日报：${result.filename}`);
      await loadDailyReports();
    } catch (error) {
      setDailyOpsMessage(error instanceof Error ? error.message : "生成日报失败。");
    } finally {
      setDailyOpsBusy(false);
    }
  };

  const openDailyReport = async (filename: string) => {
    try {
      const result = await getJson<DailyReportContent>(
        `/api/v1/research/daily-reports/${encodeURIComponent(filename)}`,
      );
      setSelectedDailyReport(result);
    } catch (error) {
      setDailyOpsMessage(error instanceof Error ? error.message : "读取日报失败。");
    }
  };

  const loadPaperAccounts = useCallback(async (preferredId?: string) => {
    try {
      const list = await getJson<PaperAccount[]>("/api/v1/paper-trading/accounts");
      setPaperAccounts(list);
      const targetId = preferredId || paperSelectedId || list[0]?.account_id || "";
      if (targetId) {
        setPaperSelectedId(targetId);
        const [sum, ords] = await Promise.all([
          getJson<PaperAccountSummary>(`/api/v1/paper-trading/accounts/${targetId}`),
          getJson<PaperOrder[]>(`/api/v1/paper-trading/accounts/${targetId}/orders?limit=50`),
        ]);
        setPaperSummary(sum);
        setPaperOrders(ords);
      } else {
        setPaperSummary(null);
        setPaperOrders([]);
      }
    } catch (error) {
      setPaperMessage(error instanceof Error ? error.message : "模拟账户读取失败。");
    }
  }, [paperSelectedId]);

  const createPaperAccount = async () => {
    setPaperBusy(true);
    setPaperMessage("");
    try {
      const acc = await postJson<PaperAccount>("/api/v1/paper-trading/accounts", {
        name: paperNewName.trim() || "模拟账户",
        initial_cash: paperNewCash.trim() || "1000000",
      });
      setPaperMessage(`已创建模拟账户：${acc.name}（${acc.account_id}）`);
      await loadPaperAccounts(acc.account_id);
    } catch (error) {
      setPaperMessage(error instanceof Error ? error.message : "创建模拟账户失败。");
    } finally {
      setPaperBusy(false);
    }
  };

  const submitPaperOrder = async () => {
    if (!paperSelectedId) {
      setPaperMessage("请先创建或选择一个模拟账户。");
      return;
    }
    setPaperBusy(true);
    setPaperMessage("");
    try {
      const ord = await postJson<PaperOrder>(
        `/api/v1/paper-trading/accounts/${paperSelectedId}/orders`,
        {
          trade_date: tradeDate,
          instrument_id: paperOrderInst.trim().toUpperCase(),
          side: paperOrderSide,
          quantity: Number(paperOrderQty),
          price: paperOrderPrice.trim(),
          notes: paperOrderNotes.trim() || null,
        },
      );
      setPaperMessage(
        ord.status === "filled"
          ? `模拟成交：${ord.side} ${ord.instrument_id} ${ord.quantity}股 @ ${ord.price}（费用 ${ord.total_fees}）`
          : `风控拒单：${ord.reason ?? "未通过校验"}`,
      );
      await loadPaperAccounts(paperSelectedId);
    } catch (error) {
      setPaperMessage(error instanceof Error ? error.message : "下单失败。");
    } finally {
      setPaperBusy(false);
    }
  };

  const runMultiAgentResearch = async () => {
    const target = agentInstrumentId.trim().toUpperCase();
    if (!target) {
      setAgentError("请输入证券代码。");
      setAgentReport(null);
      return;
    }
    setAgentBusy(true);
    setAgentError("");
    const effectiveAsof = resolveAsof();
    try {
      const result = await postJson<MultiAgentResearchReport>(
        "/api/v1/research/reports/generate",
        {
          instrument_id: target,
          trade_date: tradeDate,
          asof: effectiveAsof,
          benchmark_index_id: agentBenchmarkId.trim().toUpperCase() || null,
          fundamental_source: agentFundamentalSource.trim() || null,
        },
      );
      setAgentReport(result);
    } catch (error) {
      setAgentReport(null);
      setAgentError(error instanceof Error ? error.message : "生成投研报告失败。");
    } finally {
      setAgentBusy(false);
    }
  };

  const downloadMarkdownReport = (report: MultiAgentResearchReport) => {
    const blob = new Blob([report.markdown_report], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `agu_research_${report.instrument_id}_${report.trade_date}.md`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const runMarketScanner = async (overridePreset?: string) => {
    const activePreset = overridePreset !== undefined ? overridePreset : scanPreset;
    if (overridePreset !== undefined) setScanPreset(overridePreset);
    setScanBusy(true);
    setScanError("");
    const effectiveAsof = resolveAsof();
    try {
      const result = await postJson<MarketScanResult>(
        "/api/v1/market-data/screening/scan",
        {
          trade_date: tradeDate,
          asof: effectiveAsof,
          preset: activePreset || null,
          min_return_20d_pct: scanMinRet20.trim() ? Number(scanMinRet20) : null,
          max_rsi14: scanMaxRsi.trim() ? Number(scanMaxRsi) : null,
          min_volume_ratio_20: scanMinVolRatio.trim() ? Number(scanMinVolRatio) : null,
          exclude_st: scanExcludeSt,
          sort_by: scanSortBy,
          limit: 50,
        },
      );
      setScanResult(result);
    } catch (error) {
      setScanResult(null);
      setScanError(error instanceof Error ? error.message : "全市场扫描失败。");
    } finally {
      setScanBusy(false);
    }
  };

  const runTechnicalAnalysis = async (overrideInstrument?: string) => {
    const targetInstrument = (overrideInstrument ?? taInstrumentId).trim().toUpperCase();
    if (!targetInstrument) {
      setTaError("请输入证券代码，例如 600519.SH。");
      setTaResult(null);
      return;
    }
    if (overrideInstrument) {
      setTaInstrumentId(targetInstrument);
    }
    const lookbackNum = Math.min(250, Math.max(20, Number(taLookback) || 120));
    const effectiveAsof = resolveAsof();
    setTaBusy(true);
    setTaError("");
    setTaUsedAsof(effectiveAsof);
    const query = new URLSearchParams({
      instrument_id: targetInstrument,
      trade_date: tradeDate,
      asof: effectiveAsof,
      lookback_sessions: String(lookbackNum),
    });
    if (taBenchmarkId.trim()) {
      query.set("benchmark_index_id", taBenchmarkId.trim().toUpperCase());
    }
    try {
      const result = await getJson<TechnicalAnalysisResult>(
        `/api/v1/market-data/technical/analysis?${query.toString()}`,
      );
      setTaResult(result);
    } catch (error) {
      setTaResult(null);
      setTaError(error instanceof Error ? error.message : "技术分析请求失败。");
    } finally {
      setTaBusy(false);
    }
  };

  const runFundamentalAnalysis = async () => {
    if (!fundamentalInstrumentId.trim()) {
      setFundamentalError("请输入证券代码。");
      setFundamentalResult(null);
      return;
    }
    setFundamentalBusy(true);
    setFundamentalError("");
    const query = new URLSearchParams({
      instrument_id: fundamentalInstrumentId.trim(),
      asof: resolveAsof(),
    });
    if (fundamentalSource.trim()) {
      query.set("source", fundamentalSource.trim());
    }
    try {
      const result = await getJson<FundamentalSnapshotResult>(
        `/api/v1/market-data/fundamentals/analysis/asof?${query.toString()}`,
      );
      setFundamentalResult(result);
    } catch (error) {
      setFundamentalResult(null);
      setFundamentalError(
        error instanceof Error ? error.message : "基本面分析失败。",
      );
    } finally {
      setFundamentalBusy(false);
    }
  };

  const runTechnicalBacktest = async () => {
    setBacktestBusy(true);
    setBacktestError("");
    setCostSensitivityResult(null);
    setCostSensitivityError("");
    setWalkForwardResult(null);
    setWalkForwardError("");
    try {
      const result = await postJson<TechnicalMomentumBacktestResult>(
        "/api/v1/backtests/technical-momentum",
        buildBacktestRequest(),
      );
      setBacktestResult(result);
    } catch (error) {
      setBacktestResult(null);
      setBacktestError(error instanceof Error ? error.message : "回测失败。");
    } finally {
      setBacktestBusy(false);
    }
  };

  const runWalkForwardBacktest = async () => {
    setBacktestResult(null);
    setBacktestError("");
    setCostSensitivityResult(null);
    setCostSensitivityError("");
    setWalkForwardBusy(true);
    setWalkForwardError("");
    try {
      const result = await postJson<WalkForwardBacktestResult>(
        "/api/v1/backtests/technical-momentum/walk-forward",
        {
          ...buildBacktestRequest(),
          train_sessions: Number(walkForwardTrainSessions),
          test_sessions: Number(walkForwardTestSessions),
          step_sessions: Number(walkForwardStepSessions),
          expanding: true,
        },
      );
      setWalkForwardResult(result);
    } catch (error) {
      setWalkForwardResult(null);
      setWalkForwardError(
        error instanceof Error ? error.message : "Walk-forward 回测失败。",
      );
    } finally {
      setWalkForwardBusy(false);
    }
  };

  const runCostSensitivity = async () => {
    setBacktestResult(null);
    setBacktestError("");
    setWalkForwardResult(null);
    setWalkForwardError("");
    setCostSensitivityBusy(true);
    setCostSensitivityError("");
    try {
      const result = await postJson<CostSensitivityResult>(
        "/api/v1/backtests/technical-momentum/cost-sensitivity",
        {
          ...buildBacktestRequest(),
          scenarios: [
            { name: "滑点 20bp", slippage_bps: "20" },
            { name: "佣金翻倍", commission_rate: "0.0006" },
            {
              name: "压力成本",
              commission_rate: "0.0006",
              slippage_bps: "30",
            },
          ],
        },
      );
      setCostSensitivityResult(result);
    } catch (error) {
      setCostSensitivityResult(null);
      setCostSensitivityError(
        error instanceof Error ? error.message : "成本敏感性分析失败。",
      );
    } finally {
      setCostSensitivityBusy(false);
    }
  };

  const taMainOption = useMemo<EChartsOption>(() => {
    const pts = taResult?.series ?? [];
    const dates = pts.map((p) => p.trade_date);
    const markLines = [
      ...(taResult?.support_levels ?? []).map((lvl) => ({
        yAxis: lvl.price,
        name: `支撑 ${lvl.basis}`,
        lineStyle: { color: "#49b882", type: "dashed" as const, width: 1 },
        label: { formatter: `支撑 ${lvl.price.toFixed(2)}`, color: "#72d5a2" },
      })),
      ...(taResult?.resistance_levels ?? []).map((lvl) => ({
        yAxis: lvl.price,
        name: `压力 ${lvl.basis}`,
        lineStyle: { color: "#e25d5d", type: "dashed" as const, width: 1 },
        label: { formatter: `压力 ${lvl.price.toFixed(2)}`, color: "#f08c8c" },
      })),
    ];
    const overlaySeries: EChartsOption["series"] = [
      {
        name: "K线",
        type: "candlestick",
        // ECharts expects [open, close, low, high]
        data: pts.map((p) => [p.open, p.close, p.low, p.high]),
        itemStyle: {
          color: "#e25d5d",
          color0: "#49b882",
          borderColor: "#e25d5d",
          borderColor0: "#49b882",
        },
        markLine: { symbol: "none", silent: true, data: markLines },
      },
      { name: "MA5", type: "line", showSymbol: false, smooth: true,
        lineStyle: { width: 1.2 }, data: pts.map((p) => p.ma5) },
      { name: "MA10", type: "line", showSymbol: false, smooth: true,
        lineStyle: { width: 1.2 }, data: pts.map((p) => p.ma10) },
      { name: "MA20", type: "line", showSymbol: false, smooth: true,
        lineStyle: { width: 1.4 }, data: pts.map((p) => p.ma20) },
      { name: "MA60", type: "line", showSymbol: false, smooth: true,
        lineStyle: { width: 1.4 }, data: pts.map((p) => p.ma60) },
    ];
    if (taShowBoll) {
      overlaySeries.push(
        {
          name: "BOLL上轨",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1, type: "dashed", color: "#9c88ff" },
          data: pts.map((p) => p.boll_upper),
        },
        {
          name: "BOLL下轨",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1, type: "dashed", color: "#9c88ff" },
          data: pts.map((p) => p.boll_lower),
        },
      );
    }
    return {
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      legend: { top: 0, textStyle: { color: "#9aa8b8", fontSize: 11 } },
      grid: { left: 60, right: 24, top: 34, bottom: 52 },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: true,
        axisLabel: { color: "#9aa8b8" },
        axisLine: { lineStyle: { color: "#344354" } },
      },
      yAxis: {
        scale: true,
        axisLabel: { color: "#9aa8b8" },
        splitLine: { lineStyle: { color: "#263544" } },
      },
      dataZoom: [
        { type: "inside", start: 0, end: 100 },
        { type: "slider", height: 18, bottom: 10, start: 0, end: 100 },
      ],
      series: overlaySeries,
    };
  }, [taResult, taShowBoll]);

  const taSubOption = useMemo<EChartsOption>(() => {
    const pts = taResult?.series ?? [];
    const dates = pts.map((p) => p.trade_date);
    const oscSeries: EChartsOption["series"] = taSubchart === "MACD"
      ? [
          {
            name: "MACD柱",
            type: "bar",
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: pts.map((p) => ({
              value: p.macd_hist,
              itemStyle: { color: (p.macd_hist ?? 0) >= 0 ? "#e25d5d" : "#49b882" },
            })),
          },
          {
            name: "DIF",
            type: "line",
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.3, color: "#f6c95e" },
            data: pts.map((p) => p.macd_dif),
          },
          {
            name: "DEA",
            type: "line",
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.3, color: "#5ec2f6" },
            data: pts.map((p) => p.macd_dea),
          },
        ]
      : [
          {
            name: "K",
            type: "line",
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.3, color: "#f6c95e" },
            data: pts.map((p) => p.kdj_k),
          },
          {
            name: "D",
            type: "line",
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.3, color: "#5ec2f6" },
            data: pts.map((p) => p.kdj_d),
          },
          {
            name: "J",
            type: "line",
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.2, color: "#d48cf5" },
            data: pts.map((p) => p.kdj_j),
          },
        ];
    return {
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      grid: [
        { left: 60, right: 24, top: 14, height: "34%" },
        { left: 60, right: 24, top: "58%", height: "30%" },
      ],
      xAxis: [
        {
          type: "category",
          data: dates,
          axisLabel: { show: false },
          axisLine: { lineStyle: { color: "#344354" } },
        },
        {
          type: "category",
          gridIndex: 1,
          data: dates,
          axisLabel: { color: "#9aa8b8" },
          axisLine: { lineStyle: { color: "#344354" } },
        },
      ],
      yAxis: [
        {
          scale: true,
          splitNumber: 2,
          axisLabel: { color: "#9aa8b8", fontSize: 10 },
          splitLine: { lineStyle: { color: "#263544" } },
        },
        {
          gridIndex: 1,
          scale: true,
          splitNumber: 2,
          axisLabel: { color: "#9aa8b8", fontSize: 10 },
          splitLine: { lineStyle: { color: "#263544" } },
        },
      ],
      dataZoom: [
        { type: "inside", xAxisIndex: [0, 1], start: 0, end: 100 },
      ],
      series: [
        {
          name: "成交量",
          type: "bar",
          data: pts.map((p) => ({
            value: p.volume,
            itemStyle: { color: p.close >= p.open ? "#b84a4a" : "#3a8f67" },
          })),
        },
        ...oscSeries,
      ],
    };
  }, [taResult, taSubchart]);

  const sentimentTrendOption = useMemo<EChartsOption>(() => {
    const items = data.sentimentTrend?.items ?? [];
    return {
      tooltip: { trigger: "axis" },
      legend: { top: 0, textStyle: { color: "#9aa8b8", fontSize: 11 } },
      grid: { left: 52, right: 58, top: 32, bottom: 36 },
      xAxis: {
        type: "category",
        data: items.map((item) => item.trade_date),
        axisLabel: { color: "#9aa8b8" },
        axisLine: { lineStyle: { color: "#344354" } },
      },
      yAxis: [
        {
          type: "value",
          name: "上涨%",
          min: 0,
          max: 100,
          axisLabel: { color: "#9aa8b8", formatter: "{value}%" },
          splitLine: { lineStyle: { color: "#263544" } },
        },
        {
          type: "value",
          name: "成交额(亿)",
          axisLabel: { color: "#9aa8b8" },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          type: "bar",
          name: "成交额(亿)",
          yAxisIndex: 1,
          itemStyle: { color: "#325270" },
          data: items.map((item) => item.total_turnover == null
            ? null
            : Number((Number(item.total_turnover) / 100_000_000).toFixed(2))),
        },
        {
          type: "line",
          name: "上涨占比%",
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2, color: "#f6c95e" },
          data: items.map((item) => item.advance_ratio_pct),
        },
      ],
    };
  }, [data.sentimentTrend]);

  const sectorOption = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis", formatter: "{b}<br/>{a}: {c}%" },
    grid: { left: 58, right: 24, top: 24, bottom: 56 },
    xAxis: {
      type: "category",
      data: data.sectors.map((item) => item.sector_name),
      axisLabel: { interval: 0, rotate: 28, color: "#9aa8b8" },
      axisLine: { lineStyle: { color: "#344354" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#9aa8b8", formatter: "{value}%" },
      splitLine: { lineStyle: { color: "#263544" } },
    },
    series: [{
      type: "bar",
      name: "5日涨跌幅",
      data: data.sectors.map((item) => item.return_5d_pct),
      itemStyle: { borderRadius: [5, 5, 0, 0] },
    }],
  }), [data.sectors]);

  const backtestEquityOption = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis" },
    grid: { left: 64, right: 24, top: 24, bottom: 42 },
    xAxis: {
      type: "category",
      data: backtestResult?.equity_curve.map((point) => point.trade_date) ?? [],
      axisLabel: { color: "#9aa8b8" },
      axisLine: { lineStyle: { color: "#344354" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#9aa8b8" },
      splitLine: { lineStyle: { color: "#263544" } },
    },
    series: [{
      type: "line",
      name: "组合净值",
      showSymbol: false,
      connectNulls: false,
      data: backtestResult?.equity_curve.map(
        (point) => point.equity == null ? null : Number(point.equity),
      ) ?? [],
    }],
  }), [backtestResult]);

  const walkForwardEquityOption = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis" },
    grid: { left: 64, right: 24, top: 24, bottom: 42 },
    xAxis: {
      type: "category",
      data: walkForwardResult?.stitched_equity_curve.map((point) => point.trade_date) ?? [],
      axisLabel: { color: "#9aa8b8" },
      axisLine: { lineStyle: { color: "#344354" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#9aa8b8" },
      splitLine: { lineStyle: { color: "#263544" } },
    },
    series: [{
      type: "line",
      name: "拼接 OOS 净值指数",
      showSymbol: false,
      connectNulls: false,
      data: walkForwardResult?.stitched_equity_curve.map(
        (point) => point.equity_index == null ? null : Number(point.equity_index),
      ) ?? [],
    }],
  }), [walkForwardResult]);

  const rowCounts = data.summary?.row_counts ?? {};
  const regimeLabel = data.regime?.phase ?? "暂无数据";
  const regimeTone = regimeLabel === "hot" || regimeLabel === "strong"
    ? "positive"
    : regimeLabel === "weak" || regimeLabel === "risk_off"
      ? "negative"
      : "normal";

  return (
    <main className="app-shell">
      <header className="topbar">
        <div>
          <div className="brand-mark">AGU <span>RESEARCH</span></div>
          <p>本地 A 股研究工作台</p>
        </div>
        <div className="local-only"><span className="status-dot" /> 本地研究 · 不自动交易</div>
      </header>

      <div className="workbench-layout">
        <WorkbenchNav
          active={activeModule}
          onSelect={(mod) => setActiveModule(mod)}
          activeInstrument={taInstrumentId}
        />
        <div className="workbench-content">
      <section className="hero">
        <div>
          <div className="eyebrow">MARKET OVERVIEW / POINT-IN-TIME</div>
          <h1>市场全景</h1>
          <p>所有指标按指定交易日与信息截止时间计算；缺失数据不自动填零。</p>
        </div>
        <form className="query-bar" onSubmit={(event) => { event.preventDefault(); void refresh(); }}>
          <label>
            查询模式
            <div className="asof-mode-toggle" role="group" aria-label="查询模式">
              <button
                type="button"
                className={asofMode === "latest" ? "active" : ""}
                onClick={() => setAsofMode("latest")}
              >
                日常复盘
              </button>
              <button
                type="button"
                className={asofMode === "pit" ? "active" : ""}
                onClick={() => setAsofMode("pit")}
              >
                严格 PIT
              </button>
            </div>
          </label>
          <label>交易日<input type="date" value={tradeDate} onChange={(event) => { setTradeDate(event.target.value); setAutoLandedNotice(""); }} /></label>
          {asofMode === "pit" && (
            <>
              <label>截止日期<input type="date" value={asofDate} onChange={(event) => setAsofDate(event.target.value)} /></label>
              <label>截止时间<input type="time" value={asofTime} onChange={(event) => setAsofTime(event.target.value)} /></label>
            </>
          )}
          <label>基准指数<input value={indexId} onChange={(event) => setIndexId(event.target.value.toUpperCase())} /></label>
          <button type="submit" disabled={loading}>{loading ? "更新中…" : "刷新数据"}</button>
          <button type="button" className="secondary-button" disabled={snapshotBusy || loading} onClick={() => void saveDailyReview()}>{snapshotBusy ? "保存中…" : "保存复盘"}</button>
          {snapshotMessage && <p className="snapshot-status">{snapshotMessage}</p>}
        </form>
      </section>

      {autoLandedNotice && (
        <div className="info-strip">
          <strong>自动定位</strong>
          <span>{autoLandedNotice}</span>
        </div>
      )}

      {data.summary?.instrument_coverage?.is_sample_pool && (
        <div className="info-strip">
          <span className="scope-badge">样本池口径</span>
          <span>
            当前日线覆盖 {data.summary.instrument_coverage.covered_daily_bar_instruments} / {data.summary.instrument_coverage.total_master_instruments} 只标的
            （{data.summary.instrument_coverage.coverage_pct == null ? "—" : `${formatNumber(data.summary.instrument_coverage.coverage_pct)}%`}），
            以下广度与成交额仅反映已同步样本池，不代表全市场。
          </span>
        </div>
      )}

      {(data.summary?.unknown_listing_date_count ?? 0) > 0 && (
        <div className="warning-strip">
          <strong>上市日期缺失</strong>
          <span>
            {data.summary?.unknown_listing_date_count} 只股票缺上市日期，已从证券池排除，请运行 Sync-FreeData.ps1 -SyncLifespans -SeedRules。
          </span>
        </div>
      )}

      {errors.length > 0 && (
        <div className="error-strip">
          <strong>部分数据暂不可用</strong>
          <ul>{errors.map((error) => <li key={error}>{error}</li>)}</ul>
        </div>
      )}


      {data.reviewWarnings.length > 0 && (
        <div className="warning-strip">
          <strong>数据质量提醒</strong>
          <ul>{data.reviewWarnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
        </div>
      )}
      {activeModule === "overview" && (
      <>
      <section className="metric-grid">
        <Metric label="市场环境（实验规则）" value={regimeLabel} detail={data.regime?.explanation} tone={regimeTone} />
        <Metric label="上涨家数" value={formatNumber(data.breadth?.advancers, 0)} detail={`下跌 ${formatNumber(data.breadth?.decliners, 0)} · 平盘 ${formatNumber(data.breadth?.unchanged, 0)}`} tone="positive" />
        <Metric label="上涨比例" value={data.breadth?.advance_ratio_pct == null ? "—" : `${formatNumber(data.breadth.advance_ratio_pct)}%`} detail={`统计样本 ${formatNumber(data.breadth?.observed_count, 0)}`} />
        <Metric label={data.summary?.instrument_coverage?.is_sample_pool ? "成交额（样本池口径）" : "全市场成交额（已观测）"} value={formatMoney(data.activity?.total_turnover)} detail={`成交额覆盖 ${formatNumber(data.activity?.turnover_coverage_pct)}%`} />
        <Metric label="成交额扩张" value={data.expansion?.expansion_pct == null ? "—" : `${formatNumber(Number(data.expansion.expansion_pct))}%`} detail={`匹配样本 ${formatNumber(data.expansion?.matched_turnover_instruments, 0)}`} tone={data.expansion?.expansion_pct == null ? "normal" : Number(data.expansion.expansion_pct) >= 0 ? "positive" : "negative"} />
        <Metric label="涨停 / 跌停" value={`${formatNumber(data.limits?.limit_up_count, 0)} / ${formatNumber(data.limits?.limit_down_count, 0)}`} detail={`涨跌停分类覆盖 ${formatNumber(data.limits?.coverage_pct)}%`} />
        <Metric label="最高已知连板" value={data.ladder?.max_known_board_height == null ? "—" : `${data.ladder.max_known_board_height} 板`} detail={`连板计算覆盖 ${formatNumber(data.ladder?.streak_coverage_pct)}%`} />
        <Metric label="首板晋级率" value={data.ladder?.promotion_rate_pct == null ? "—" : `${formatNumber(data.ladder.promotion_rate_pct)}%`} detail={`有效样本 ${formatNumber(data.ladder?.promotion_sample_count, 0)}`} />
      </section>

      <section className="content-grid">
        <Panel title="市场情绪结构" hint="基于日线可证实状态">
          <div className="ladder-grid">
            <div><span>首板</span><strong>{formatNumber(data.ladder?.first_board_count, 0)}</strong></div>
            <div><span>二板</span><strong>{formatNumber(data.ladder?.second_board_count, 0)}</strong></div>
            <div><span>三板</span><strong>{formatNumber(data.ladder?.third_board_count, 0)}</strong></div>
            <div><span>四板及以上</span><strong>{formatNumber(data.ladder?.four_plus_board_count, 0)}</strong></div>
          </div>
          <div className="subtle-note">
            触板未封板 {formatNumber(data.limits?.touched_up_unsealed_count, 0)} 只。日线数据不能还原真实开板次数、封单量或封板时间。
          </div>
          <div className="subtle-note">
            市场环境评分：{data.regime?.score ?? "—"}；可用组件 {data.regime?.available_components ?? 0}/3；指标覆盖 {formatNumber(data.regime?.coverage_pct)}%。
          </div>
        </Panel>

        <Panel title="行业轮动" hint="多周期相对强弱 · 严格时点版本">
          <div className="quick-chips">
            <span>排序依据：</span>
            {[
              ["return_5d_pct", "5日涨幅"],
              ["return_1d_pct", "1日涨幅"],
              ["return_20d_pct", "20日涨幅"],
              ["rs_5d_pct", "5日超额RS"],
              ["rank_change", "排名跃升"],
            ].map(([key, label]) => (
              <button
                key={key}
                type="button"
                className={sectorSortBy === key ? "active-chip" : ""}
                onClick={() => setSectorSortBy(key)}
              >
                {label}
              </button>
            ))}
          </div>
          {data.sectors.length > 0 ? (
            <>
              <ReactECharts option={sectorOption} style={{ height: 260 }} notMerge />
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th>行业</th><th>1日</th><th>5日</th><th>10日</th><th>20日</th><th>RS5日</th><th>阶段</th></tr>
                  </thead>
                  <tbody>
                    {data.sectors.slice(0, 12).map((item) => (
                      <tr key={item.sector_id}>
                        <td>{item.sector_name}</td>
                        <td>{item.return_1d_pct == null ? "—" : `${formatNumber(item.return_1d_pct)}%`}</td>
                        <td>{item.return_5d_pct == null ? "—" : `${formatNumber(item.return_5d_pct)}%`}</td>
                        <td>{item.return_10d_pct == null ? "—" : `${formatNumber(item.return_10d_pct)}%`}</td>
                        <td>{item.return_20d_pct == null ? "—" : `${formatNumber(item.return_20d_pct)}%`}</td>
                        <td>{item.rs_5d_pct == null ? "—" : `${formatNumber(item.rs_5d_pct)}%`}</td>
                        <td>{item.rotation_stage ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <div className="empty-state">暂无可用行业数据。需先导入行业主表、历史成分和行业日线。</div>
          )}
        </Panel>
      </section>

      <section className="content-grid">
        <Panel title="多指数全景与风格分化" hint="大盘 vs 成长">
          <div className="screen-summary">
            <span>多头 {data.indicesOverview?.bullish_count ?? 0}</span>
            <span>震荡 {data.indicesOverview?.mixed_count ?? 0}</span>
            <span>空头 {data.indicesOverview?.bearish_count ?? 0}</span>
            <span>风格倾向：{data.indicesOverview?.style_divergence.style_bias ?? "—"}</span>
            <span>5日成长-大盘：{data.indicesOverview?.style_divergence.growth_vs_large_5d_pct == null ? "—" : `${formatNumber(data.indicesOverview.style_divergence.growth_vs_large_5d_pct, 2)}%`}</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>指数</th><th>收盘</th><th>5日</th><th>20日</th><th>年化波动</th><th>趋势</th></tr>
              </thead>
              <tbody>
                {(data.indicesOverview?.items ?? []).map((item) => (
                  <tr key={item.index_id}>
                    <td>{item.index_id}</td>
                    <td>{formatNumber(item.latest_close, 2)}</td>
                    <td>{item.return_5d_pct == null ? "—" : `${formatNumber(item.return_5d_pct, 2)}%`}</td>
                    <td>{item.return_20d_pct == null ? "—" : `${formatNumber(item.return_20d_pct, 2)}%`}</td>
                    <td>{item.annualized_volatility_20d_pct == null ? "—" : `${formatNumber(item.annualized_volatility_20d_pct, 2)}%`}</td>
                    <td>{item.trend_signal}</td>
                  </tr>
                ))}
                {!(data.indicesOverview?.items.length) && (
                  <tr><td colSpan={6}>暂无指数数据。</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </Panel>

        <Panel title="市场情绪时序趋势（近 20 交易日）" hint="上涨占比与已观测成交额">
          <div className="screen-summary">
            <span>有效交易日 {data.sentimentTrend?.sessions_count ?? 0}</span>
            <span>偏强日(≥60%) {data.sentimentTrend?.strong_breadth_sessions ?? 0}</span>
            <span>偏弱日(≤40%) {data.sentimentTrend?.weak_breadth_sessions ?? 0}</span>
            <span>最新净强势(±5%) {data.sentimentTrend?.latest_net_strong_count ?? "—"}</span>
          </div>
          {data.sentimentTrend?.items.length
            ? <ReactECharts option={sentimentTrendOption} style={{ height: 260 }} notMerge />
            : <div className="empty-state">暂无情绪时序数据。</div>}
        </Panel>
      </section>
      </>
      )}

      {activeModule === "screening" && (
      <>
      <Panel
        title="历史时点技术面候选初筛"
        hint="事件时点证券池 · 规则评分 · 不是买卖信号或回测收益"
      >
        <div className="screen-summary">
          <span>时点证券池 {formatNumber(data.technical?.universe_instruments, 0)}</span>
          <span>行情观测 {formatNumber(data.technical?.observed_instruments, 0)}</span>
          <span>合格样本 {formatNumber(data.technical?.eligible_instruments, 0)}</span>
          <span>数据/历史排除 {formatNumber(data.technical?.excluded_instruments, 0)}</span>
          <span>分类覆盖 {data.technical?.universe_classification_coverage_pct == null ? "—" : `${formatNumber(data.technical?.universe_classification_coverage_pct)}%`}</span>
        </div>
        <div className="table-wrap">
          <table className="screen-table">
            <thead>
              <tr>
                <th>股票</th><th>评分</th><th>5日</th><th>20日</th>
                <th>RSI14</th><th>量比20</th><th>ATR14%</th><th>状态 / 风险</th>
              </tr>
            </thead>
            <tbody>
              {(data.technical?.items ?? []).map((item) => (
                <tr key={item.instrument_id}>
                  <td>
                    <strong>{item.name}</strong>
                    <small>{item.instrument_id} · {item.board} · {item.security_status}</small>
                  </td>
                  <td className={item.score == null ? "" : item.score >= 3 ? "positive-cell" : item.score < 0 ? "negative-cell" : ""}>
                    {item.score ?? "—"}
                  </td>
                  <td>{item.return_5d_pct == null ? "—" : `${formatNumber(item.return_5d_pct)}%`}</td>
                  <td>{item.return_20d_pct == null ? "—" : `${formatNumber(item.return_20d_pct)}%`}</td>
                  <td>{formatNumber(item.rsi14)}</td>
                  <td>{formatNumber(item.relative_volume20, 2)}</td>
                  <td>{item.atr14_pct == null ? "—" : `${formatNumber(item.atr14_pct)}%`}</td>
                  <td>
                    <span>{item.quality_status}</span>
                    {item.risk_flags.length > 0 && <small className="risk-text">{item.risk_flags.join(", ")}</small>}
                    {item.reasons.length > 0 && <small className="reason-text" title={item.reasons.join(", ")}>{item.reasons.join(" · ")}</small>}
                  </td>
                </tr>
              ))}
              {!data.technical?.items.length && (
                <tr><td colSpan={8}>暂无技术候选。请检查行情、交易日历及数据截止时间。</td></tr>
              )}
            </tbody>
          </table>
        </div>
        {data.technical?.universe_data_warnings.length ? (
          <div className="subtle-note risk-text">
            证券池覆盖警告：{data.technical.universe_data_warnings.join(" · ")}
          </div>
        ) : null}
        <div className="subtle-note">
          {data.technical?.universe_basis ?? "技术筛选结果尚未加载。"}
        </div>
      </Panel>

      <Panel
        title="全市场多条件扫描选股器"
        hint="预设策略 + 自由组合过滤 · 可一键跳转 K 线诊断"
      >
        <div className="quick-chips">
          <span>快捷策略预设：</span>
          {[
            ["", "全部标的"],
            ["trend_momentum", "均线多头趋势"],
            ["breakout_20d", "突破20日新高"],
            ["pullback_ma20", "回踩MA20"],
            ["volume_surge", "放量上涨"],
            ["macd_kdj_cross", "MACD/KDJ金叉"],
            ["oversold_rebound", "超卖RSI≤35"],
          ].map(([key, label]) => (
            <button
              key={key || "all"}
              type="button"
              className={scanPreset === key ? "active-chip" : ""}
              onClick={() => void runMarketScanner(key)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="sample-upload">
          <label>最小20日涨幅%
            <input inputMode="decimal" value={scanMinRet20} onChange={(e) => setScanMinRet20(e.target.value)} placeholder="可选" />
          </label>
          <label>最大 RSI(14)
            <input inputMode="decimal" value={scanMaxRsi} onChange={(e) => setScanMaxRsi(e.target.value)} placeholder="可选" />
          </label>
          <label>最小20日量比
            <input inputMode="decimal" value={scanMinVolRatio} onChange={(e) => setScanMinVolRatio(e.target.value)} placeholder="可选" />
          </label>
          <label>排序依据
            <select value={scanSortBy} onChange={(e) => setScanSortBy(e.target.value)}>
              <option value="score">综合评分</option>
              <option value="return_20d_pct">20日涨幅</option>
              <option value="return_5d_pct">5日涨幅</option>
              <option value="rs_20d_pct">20日超额RS</option>
              <option value="volume_ratio_20">20日量比</option>
              <option value="rsi14">RSI(14)</option>
            </select>
          </label>
          <div className="toggle-row">
            <button type="button" disabled={scanBusy} onClick={() => void runMarketScanner()}>
              {scanBusy ? "扫描中…" : "执行扫描"}
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={() => setScanExcludeSt((prev) => !prev)}
            >
              {scanExcludeSt ? "已排除 ST" : "包含 ST"}
            </button>
          </div>
        </div>
        {scanError && <div className="error-strip">{scanError}</div>}
        {scanResult && (
          <>
            <div className="screen-summary">
              <span>扫描 {scanResult.total_scanned} 只</span>
              <span>合格 {scanResult.eligible_count} 只</span>
              <span>命中 {scanResult.matched_count} 只</span>
              <span>排除 ST {scanResult.excluded_st_count}</span>
              <span>歧义剔除 {scanResult.ambiguous_keys}</span>
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_scan_${scanResult.trade_date}.csv`,
                  ["代码", "名称", "交易所", "收盘", "日涨跌%", "5日%", "20日%", "RS20日%", "RSI14", "量比20", "评分", "信号"],
                  scanResult.items.map((item) => [
                    item.instrument_id, item.name, item.exchange, item.close,
                    item.change_pct, item.return_5d_pct, item.return_20d_pct,
                    item.rs_20d_pct, item.rsi14, item.volume_ratio_20,
                    item.score, item.signals.join(" | "),
                  ]),
                )}
              >
                导出扫描结果 CSV
              </button>
            </div>
            <div className="table-wrap">
              <table className="screen-table">
                <thead>
                  <tr><th>股票</th><th>评分</th><th>收盘</th><th>5日</th><th>20日</th><th>RS20日</th><th>RSI14</th><th>量比20</th><th>信号</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {scanResult.items.map((item) => (
                    <tr key={item.instrument_id}>
                      <td><strong>{item.name}</strong><small>{item.instrument_id} · {item.exchange}</small></td>
                      <td className={item.score >= 3 ? "positive-cell" : item.score < 0 ? "negative-cell" : ""}>{item.score}</td>
                      <td>{item.close.toFixed(2)}</td>
                      <td>{item.return_5d_pct == null ? "—" : `${formatNumber(item.return_5d_pct, 2)}%`}</td>
                      <td>{item.return_20d_pct == null ? "—" : `${formatNumber(item.return_20d_pct, 2)}%`}</td>
                      <td>{item.rs_20d_pct == null ? "—" : `${formatNumber(item.rs_20d_pct, 2)}%`}</td>
                      <td>{formatNumber(item.rsi14, 2)}</td>
                      <td>{formatNumber(item.volume_ratio_20, 2)}</td>
                      <td><small>{item.signals.join(" · ") || "—"}</small></td>
                      <td>
                        <button
                          type="button"
                          className="secondary-button"
                          onClick={() => {
                            void runTechnicalAnalysis(item.instrument_id);
                            document.getElementById("ta-workbench-anchor")?.scrollIntoView({ behavior: "smooth" });
                          }}
                        >
                          看K线
                        </button>
                      </td>
                    </tr>
                  ))}
                  {scanResult.items.length === 0 && (
                    <tr><td colSpan={10}>当前筛选条件下无匹配股票。</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Panel>
      </>
      )}

      {activeModule === "stock" && (
      <>
      <div id="ta-workbench-anchor" />
      <Panel
        title="个股技术分析与形态诊断"
        hint="严格时点 OHLCV · 确定性指标与形态 · 非交易建议"
      >
        <div className="sample-upload">
          <label>证券代码
            <input
              value={taInstrumentId}
              onChange={(event) => setTaInstrumentId(event.target.value.toUpperCase())}
              placeholder="例如 600519.SH"
            />
          </label>
          <label>相对强弱基准
            <input
              value={taBenchmarkId}
              onChange={(event) => setTaBenchmarkId(event.target.value.toUpperCase())}
              placeholder="000300.SH"
            />
          </label>
          <label>回溯交易日数
            <input
              inputMode="numeric"
              value={taLookback}
              onChange={(event) => setTaLookback(event.target.value)}
            />
          </label>
          <div className="toggle-row">
            <button
              type="button"
              disabled={taBusy}
              onClick={() => void runTechnicalAnalysis()}
            >
              {taBusy ? "计算中…" : "分析个股"}
            </button>
          </div>
        </div>
        <div className="quick-chips">
          <span>快捷标的：</span>
          {["600519.SH", "000001.SZ", "300750.SZ", "002594.SZ", "920566.BJ"].map((code) => (
            <button
              key={code}
              type="button"
              onClick={() => void runTechnicalAnalysis(code)}
            >
              {code}
            </button>
          ))}
          <button
            type="button"
            className={taSubchart === "MACD" ? "active-chip" : ""}
            onClick={() => setTaSubchart("MACD")}
          >
            副图：MACD
          </button>
          <button
            type="button"
            className={taSubchart === "KDJ" ? "active-chip" : ""}
            onClick={() => setTaSubchart("KDJ")}
          >
            副图：KDJ
          </button>
          <button
            type="button"
            className={taShowBoll ? "active-chip" : ""}
            onClick={() => setTaShowBoll((prev) => !prev)}
          >
            {taShowBoll ? "隐藏布林带" : "显示布林带"}
          </button>
        </div>
        {taError && <div className="error-strip">{taError}</div>}
        {taResult && (
          <>
            <div className="screen-summary">
              <span>{taResult.instrument_name ?? taResult.instrument_id}（{taResult.instrument_id}）</span>
              <span>最新交易日：{taResult.latest_trade_date ?? "—"}</span>
              <span>样本：{taResult.observed_bars} 根（{taResult.data_quality}）</span>
              <span>歧义排除：{taResult.ambiguous_keys}</span>
              <span>查询 asof：{taUsedAsof || taResult.asof}</span>
            </div>
            {taResult.latest ? (
              <>
                <div className="metric-grid">
                  <Metric
                    label="最新收盘 / 日涨跌"
                    value={formatNumber(taResult.latest.close, 2)}
                    detail={`日涨跌 ${taResult.latest.change_pct == null ? "—" : `${formatNumber(taResult.latest.change_pct, 2)}%`}`}
                    tone={taResult.latest.change_pct == null ? "normal" : taResult.latest.change_pct >= 0 ? "positive" : "negative"}
                  />
                  <Metric
                    label="5日 / 20日涨跌幅"
                    value={taResult.return_5d_pct == null ? "—" : `${formatNumber(taResult.return_5d_pct, 2)}%`}
                    detail={`20日 ${taResult.return_20d_pct == null ? "—" : `${formatNumber(taResult.return_20d_pct, 2)}%`} · 60日 ${taResult.return_60d_pct == null ? "—" : `${formatNumber(taResult.return_60d_pct, 2)}%`}`}
                  />
                  <Metric
                    label="RSI(14) / 量比(20)"
                    value={formatNumber(taResult.latest.rsi14, 2)}
                    detail={`量比20 ${formatNumber(taResult.latest.volume_ratio_20, 2)} · ATR14% ${taResult.latest.atr14_pct == null ? "—" : `${formatNumber(taResult.latest.atr14_pct, 2)}%`}`}
                  />
                  <Metric
                    label={`相对基准强弱 (${taResult.relative_strength.benchmark_index_id ?? "—"})`}
                    value={taResult.relative_strength.rs_20d_pct == null ? "—" : `${formatNumber(taResult.relative_strength.rs_20d_pct, 2)}%`}
                    detail={taResult.relative_strength.available
                      ? `RS5日 ${taResult.relative_strength.rs_5d_pct == null ? "—" : `${formatNumber(taResult.relative_strength.rs_5d_pct, 2)}%`} · 对齐 ${taResult.relative_strength.aligned_sessions} 日`
                      : `不可用：${taResult.relative_strength.unavailable_reason ?? "数据不足"}`}
                    tone={taResult.relative_strength.rs_20d_pct == null ? "normal" : taResult.relative_strength.rs_20d_pct >= 0 ? "positive" : "negative"}
                  />
                </div>
                <ReactECharts option={taMainOption} style={{ height: 340, marginTop: 14 }} notMerge />
                <ReactECharts option={taSubOption} style={{ height: 220 }} notMerge />
                <h3 className="subsection-title">确定性形态与技术信号（{taResult.signals.length}）</h3>
                {taResult.signals.length > 0 ? (
                  <div className="signal-list">
                    {taResult.signals.map((sig) => (
                      <div
                        key={sig.code}
                        className={`signal-badge signal-${sig.direction}`}
                        title={JSON.stringify(sig.evidence)}
                      >
                        <strong>{sig.name}</strong>
                        <span>{sig.category} · {Object.entries(sig.evidence).slice(0, 2).map(([k, v]) => `${k}=${String(v)}`).join(" ")}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="subtle-note">当前最新 K 线未触发已定义的形态/指标信号。</div>
                )}
                <h3 className="subsection-title">关键支撑位与压力位</h3>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr><th>类型</th><th>价位</th><th>距最新收盘</th><th>依据</th><th>参考日期</th></tr>
                    </thead>
                    <tbody>
                      {[...taResult.resistance_levels, ...taResult.support_levels].map((lvl) => (
                        <tr key={`${lvl.kind}-${lvl.basis}-${lvl.price}`}>
                          <td className={lvl.kind === "support" ? "positive-cell" : "negative-cell"}>
                            {lvl.kind === "support" ? "支撑" : "压力"}
                          </td>
                          <td>{lvl.price.toFixed(2)}</td>
                          <td>{lvl.distance_pct > 0 ? "+" : ""}{lvl.distance_pct.toFixed(2)}%</td>
                          <td>{lvl.basis}</td>
                          <td>{lvl.reference_date ?? "—"}</td>
                        </tr>
                      ))}
                      {taResult.support_levels.length === 0 && taResult.resistance_levels.length === 0 && (
                        <tr><td colSpan={5}>当前样本内未识别出显著支撑/压力位。</td></tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <div className="empty-state">当前截至时间内未找到该证券的可用日线数据。</div>
            )}
            {taResult.warnings.length > 0 && (
              <div className="subtle-note risk-text">
                数据质量提示：{taResult.warnings.join(" · ")}
              </div>
            )}
            <div className="subtle-note">{taResult.disclaimer}</div>
          </>
        )}
      </Panel>
      </>
      )}

      {activeModule === "ai_ops" && (
      <Panel
        title="AI 多智能体投研工作台"
        hint="确定性计算 · 多角色协作 · 多空辩论 · 证据核验"
      >
        <div className="sample-upload">
          <label>研究标的
            <input value={agentInstrumentId} onChange={(e) => setAgentInstrumentId(e.target.value.toUpperCase())} placeholder="600519.SH" />
          </label>
          <label>基准指数
            <input value={agentBenchmarkId} onChange={(e) => setAgentBenchmarkId(e.target.value.toUpperCase())} placeholder="000300.SH" />
          </label>
          <label>财报数据源（可选）
            <input value={agentFundamentalSource} onChange={(e) => setAgentFundamentalSource(e.target.value)} placeholder="留空则标记数据不足" />
          </label>
          <div className="toggle-row">
            <button type="button" disabled={agentBusy} onClick={() => void runMultiAgentResearch()}>
              {agentBusy ? "生成中…" : "生成多智能体研报"}
            </button>
          </div>
        </div>
        {agentError && <div className="error-strip">{agentError}</div>}
        {agentReport && (
          <>
            <div className="screen-summary">
              <span><strong>{agentReport.instrument_name ?? agentReport.instrument_id}</strong>（{agentReport.instrument_id}）</span>
              <span>综合立场：{agentReport.overall_stance}</span>
              <span>确定性评分：{agentReport.conviction_score} / -100~100</span>
              <span>风险等级：{agentReport.risk_review.risk_level}</span>
              <span className={agentReport.audit.passed ? "positive-cell" : "risk-text"}>
                证据核验：{agentReport.audit.passed ? "通过" : "未通过"}（{agentReport.audit.cited_evidence_ids}/{agentReport.audit.total_evidence_items}）
              </span>
              <button type="button" className="secondary-button" onClick={() => downloadMarkdownReport(agentReport)}>
                下载 Markdown 研报
              </button>
            </div>
            <div className="subtle-note">{agentReport.executive_summary}</div>
            <div className="agent-grid">
              {agentReport.analyst_opinions.map((op) => (
                <article className="agent-card" key={op.role_id}>
                  <div className="agent-card-head">
                    <strong>{op.role_name}</strong>
                    <span>{op.stance} · {op.confidence}</span>
                  </div>
                  <p>{op.summary}</p>
                  {op.key_points.map((pt) => <small key={pt}>· {pt}</small>)}
                </article>
              ))}
            </div>
            <div className="content-grid">
              <div className="agent-card">
                <strong>多空辩论 · 多头论据</strong>
                {agentReport.debate.bull_thesis.length > 0
                  ? agentReport.debate.bull_thesis.map((t) => <small key={t}>+ {t}</small>)
                  : <small>暂无显著多头论据。</small>}
              </div>
              <div className="agent-card">
                <strong>多空辩论 · 空头论据</strong>
                {agentReport.debate.bear_thesis.length > 0
                  ? agentReport.debate.bear_thesis.map((t) => <small key={t}>- {t}</small>)
                  : <small>暂无显著空头论据。</small>}
              </div>
            </div>
            <div className="subtle-note">
              <strong>平衡评估：</strong>{agentReport.debate.balance_assessment} ·{" "}
              <strong>风控参考：</strong>{agentReport.risk_review.position_guidance}
            </div>
            <details className="subtle-note">
              <summary>展开证据溯源表（{agentReport.evidence.length} 条）</summary>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th>编号</th><th>来源模块</th><th>指标</th><th>数值</th><th>说明</th></tr>
                  </thead>
                  <tbody>
                    {agentReport.evidence.map((ev) => (
                      <tr key={ev.evidence_id}>
                        <td>{ev.evidence_id}</td>
                        <td>{ev.source_module}</td>
                        <td>{ev.metric}</td>
                        <td>{ev.value}</td>
                        <td>{ev.note}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </>
        )}
      </Panel>
      )}

      {activeModule === "stock" && (
      <Panel
        title="基本面质量诊断"
        hint="财报公告/入库时点约束 · 风险提示，不是估值或买卖评级"
      >
        <div className="sample-upload">
          <label>证券代码
            <input
              value={fundamentalInstrumentId}
              onChange={(event) => setFundamentalInstrumentId(event.target.value)}
              placeholder="例如 600000.SH"
            />
          </label>
          <label>数据源标识
            <select
              value={fundamentalSource}
              onChange={(event) => setFundamentalSource(event.target.value)}
            >
              <option value="">自动选择</option>
              {(data.summary?.financial_sources ?? []).map((src) => (
                <option key={src} value={src}>{src}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="secondary-button"
            disabled={fundamentalBusy}
            onClick={() => void runFundamentalAnalysis()}
          >
            {fundamentalBusy ? "分析中…" : "查询时点基本面"}
          </button>
        </div>
        <div className="subtle-note">
          当前模式：{asofMode === "latest" ? "日常复盘（截至此刻已知全部数据）" : `严格 PIT（${asofDate} ${asofTime} 北京时间）`}。留空数据源时将在唯一可用源下自动匹配。
        </div>
        {fundamentalError && <div className="error-strip">{fundamentalError}</div>}
        {fundamentalResult && (
          <>
            <div className="screen-summary">
              <span>{fundamentalResult.instrument_id}</span>
              <span>数据质量：{fundamentalResult.data_quality}</span>
              <span>诊断：{fundamentalProfileLabel(fundamentalResult.quality_profile)}</span>
              <span>最新利润表期：{fundamentalResult.latest_income_period ?? "—"}</span>
              <span>报告年龄：{fundamentalResult.report_age_days == null ? "—" : `${fundamentalResult.report_age_days} 天`}</span>
              <span>报告数：{fundamentalResult.report_count}</span>
              <span>歧义排除：{fundamentalResult.ambiguous_keys}</span>
            </div>
            <div className="metric-grid">
              <Metric
                label="TTM 营业收入"
                value={formatMoney(fundamentalResult.revenue_ttm)}
                detail={`同比 ${formatPercentText(fundamentalResult.revenue_yoy_pct)}`}
              />
              <Metric
                label="TTM 归母净利润"
                value={formatMoney(fundamentalResult.parent_net_profit_ttm)}
                detail={`同比 ${formatPercentText(fundamentalResult.parent_net_profit_yoy_pct)}`}
                tone={fundamentalResult.parent_net_profit_ttm == null ? "normal" : Number(fundamentalResult.parent_net_profit_ttm) < 0 ? "negative" : "positive"}
              />
              <Metric
                label="TTM 经营现金流"
                value={formatMoney(fundamentalResult.operating_cash_flow_ttm)}
                detail={`现金流/净利润 ${formatDecimalText(fundamentalResult.cashflow_to_profit_ratio)}`}
                tone={fundamentalResult.operating_cash_flow_ttm == null ? "normal" : Number(fundamentalResult.operating_cash_flow_ttm) < 0 ? "negative" : "positive"}
              />
              <Metric
                label="资产负债率"
                value={formatPercentText(fundamentalResult.debt_to_asset_pct)}
                detail={`ROE ${formatPercentText(fundamentalResult.roe_pct)}`}
              />
              <Metric
                label="毛利率"
                value={formatPercentText(fundamentalResult.gross_margin_pct)}
                detail={`净利率 ${formatPercentText(fundamentalResult.net_margin_pct)}`}
              />
            </div>
            <div className="subtle-note">
              {fundamentalResult.quality_flags.length > 0
                ? <>规则风险提示：{fundamentalResult.quality_flags.map(fundamentalFlagLabel).join(" · ")}</>
                : "当前可用数据未触发已定义的规则风险项；这不代表公司没有风险。"}
            </div>
            {fundamentalResult.warnings.length > 0 && (
              <details className="subtle-note">
                <summary>查看数据质量警告</summary>
                <ul>{fundamentalResult.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
              </details>
            )}
          </>
        )}
      </Panel>
      )}

      {activeModule === "backtest_patterns" && (
      <Panel
        title="技术策略回测与基准比较"
        hint="点时信号 · T+1 执行 · 风险退出 · 不连接券商"
      >
        <div className="sample-upload">
          <label>回测开始日
            <input
              type="date"
              value={backtestStartDate}
              onChange={(event) => setBacktestStartDate(event.target.value)}
            />
          </label>
          <label>回测结束日
            <input
              type="date"
              value={backtestEndDate}
              onChange={(event) => setBacktestEndDate(event.target.value)}
            />
          </label>
          <label>初始资金（元）
            <input
              inputMode="decimal"
              value={backtestInitialCash}
              onChange={(event) => setBacktestInitialCash(event.target.value)}
            />
          </label>
          <label>基准指数代码
            <input
              value={backtestIndexId}
              onChange={(event) => setBacktestIndexId(event.target.value.toUpperCase())}
              placeholder="000300.SH"
            />
          </label>
          <div className="toggle-row" role="group" aria-label="回测交易所">
            {(data.summary?.calendar_exchanges ?? []).length === 0 ? (
              <span className="subtle-note">请先同步交易日历后再运行回测</span>
            ) : (
              (data.summary?.calendar_exchanges ?? []).map((ex) => (
                <label key={ex} style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                  <input
                    type="checkbox"
                    checked={backtestExchanges.includes(ex)}
                    onChange={(event) => {
                      setBacktestExchanges((prev) =>
                        event.target.checked
                          ? [...prev, ex]
                          : prev.filter((item) => item !== ex),
                      );
                    }}
                  />
                  {ex}
                </label>
              ))
            )}
          </div>
          <button
            type="button"
            disabled={backtestBusy || costSensitivityBusy || walkForwardBusy || backtestExchanges.length === 0}
            onClick={() => void runTechnicalBacktest()}
          >
            {backtestBusy ? "回测执行中…" : "运行技术策略回测"}
          </button>
          <button
            type="button"
            className="secondary-button"
            disabled={backtestBusy || costSensitivityBusy || walkForwardBusy || backtestExchanges.length === 0}
            onClick={() => void runCostSensitivity()}
          >
            {costSensitivityBusy ? "场景回放中…" : "运行成本敏感性分析"}
          </button>
          <label>训练窗口（交易日）
            <input
              inputMode="numeric"
              value={walkForwardTrainSessions}
              onChange={(event) => setWalkForwardTrainSessions(event.target.value)}
            />
          </label>
          <label>测试窗口（交易日）
            <input
              inputMode="numeric"
              value={walkForwardTestSessions}
              onChange={(event) => setWalkForwardTestSessions(event.target.value)}
            />
          </label>
          <label>滚动步长（交易日）
            <input
              inputMode="numeric"
              value={walkForwardStepSessions}
              onChange={(event) => setWalkForwardStepSessions(event.target.value)}
            />
          </label>
          <button
            type="button"
            className="secondary-button"
            disabled={backtestBusy || costSensitivityBusy || walkForwardBusy || backtestExchanges.length === 0}
            onClick={() => void runWalkForwardBacktest()}
          >
            {walkForwardBusy ? "OOS 窗口执行中…" : "运行 Walk-forward OOS"}
          </button>
        </div>
        <div className="subtle-note">
          默认参数：120 日指标预热、每 5 个交易日筛选、最多 10 只持仓、8% 固定止损、15% 移动止损、60 日最长持有、每 4 次候选筛选再平衡。回测使用当前配置的历史数据，不代表实盘成交。
        </div>
        {backtestError && <div className="error-strip">{backtestError}</div>}
        {backtestResult && (
          <>
            <div className="screen-summary">
              <span>交易日 {backtestResult.session_count}</span>
              <span>候选筛选 {backtestResult.screen_count}</span>
              <span>入选信号 {backtestResult.selected_signal_count}</span>
              <span>候选队列 {backtestResult.candidate_signal_count}</span>
              <span>数据截止 {backtestResult.data_asof}</span>
            </div>
            <div className="screen-summary">
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_equity_${backtestResult.start_date}_${backtestResult.end_date}.csv`,
                  ["交易日", "现金", "持仓市值", "组合净值", "陈旧持仓数", "未定价持仓数"],
                  backtestResult.equity_curve.map((point) => [
                    point.trade_date,
                    point.cash,
                    point.market_value,
                    point.equity,
                    point.stale_position_count,
                    point.unpriced_position_count,
                  ]),
                )}
              >
                导出净值曲线 CSV
              </button>
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_trades_${backtestResult.start_date}_${backtestResult.end_date}.csv`,
                  ["信号日", "执行日", "证券代码", "方向", "状态", "执行原因", "信号原因", "成交数量", "成交价格", "成交金额", "佣金", "印花税", "过户费", "总费用", "现金变化", "已实现盈亏"],
                  backtestResult.trades.map((trade) => [
                    trade.signal_date,
                    trade.execution_date,
                    trade.instrument_id,
                    trade.side,
                    trade.status,
                    trade.reason,
                    trade.signal_reason,
                    trade.filled_quantity,
                    trade.fill_price,
                    trade.gross_notional,
                    trade.commission,
                    trade.stamp_tax,
                    trade.transfer_fee,
                    trade.total_fees,
                    trade.cash_delta,
                    trade.realized_pnl,
                  ]),
                )}
              >
                导出成交明细 CSV
              </button>
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_exit_attribution_${backtestResult.start_date}_${backtestResult.end_date}.csv`,
                  ["退出信号", "卖出尝试", "成交退出", "未成交", "拒绝", "盈利次数", "亏损次数", "已实现盈亏", "卖出费用", "胜率", "平均盈亏"],
                  backtestResult.exit_attribution.map((item) => [
                    item.signal_reason,
                    item.sell_order_count,
                    item.filled_exit_count,
                    item.unfilled_exit_count,
                    item.rejected_exit_count,
                    item.profitable_exit_count,
                    item.losing_exit_count,
                    item.total_realized_pnl,
                    item.total_exit_fees,
                    item.win_rate_pct,
                    item.average_realized_pnl,
                  ]),
                )}
              >
                导出退出归因 CSV
              </button>
            </div>
            <ReactECharts option={backtestEquityOption} style={{ height: 280 }} notMerge />
            <div className="metric-grid">
              <Metric label="策略总收益" value={formatPercentText(backtestResult.metrics.total_return_pct)} />
              <Metric label="年化收益" value={formatPercentText(backtestResult.metrics.annualized_return_pct)} />
              <Metric label="最大回撤" value={formatPercentText(backtestResult.metrics.max_drawdown_pct)} />
              <Metric label="Sharpe" value={formatDecimalText(backtestResult.metrics.sharpe_ratio)} />
              <Metric label="成交订单" value={formatNumber(backtestResult.metrics.filled_order_count, 0)} detail={"总订单 " + backtestResult.metrics.order_count} />
              <Metric label="总交易费用" value={formatMoney(backtestResult.metrics.total_fees)} />
              <Metric label="最终净值" value={formatMoney(backtestResult.metrics.final_equity)} />
              <Metric label="成交率" value={formatPercentText(backtestResult.metrics.fill_rate_pct)} />
            </div>
            <h3 className="subsection-title">相对基准表现 · {backtestResult.benchmark_comparison.index_id}</h3>
            {backtestResult.benchmark_comparison.available ? (
              <div className="metric-grid">
                <Metric label="基准总收益" value={formatPercentText(backtestResult.benchmark_comparison.benchmark_total_return_pct)} />
                <Metric label="超额收益" value={formatPercentText(backtestResult.benchmark_comparison.excess_return_pct)} />
                <Metric label="Beta" value={formatDecimalText(backtestResult.benchmark_comparison.beta)} />
                <Metric label="跟踪误差" value={formatPercentText(backtestResult.benchmark_comparison.tracking_error_pct)} />
                <Metric label="信息比率" value={formatDecimalText(backtestResult.benchmark_comparison.information_ratio)} />
                <Metric label="有效日收益数" value={formatNumber(backtestResult.benchmark_comparison.observation_count, 0)} />
              </div>
            ) : (
              <div className="subtle-note risk-text">
                基准比较暂不可用：{backtestResult.benchmark_comparison.unavailable_reason ?? "指数历史数据不足。"}
              </div>
            )}
            {backtestResult.exit_attribution.length > 0 && (
              <>
                <h3 className="subsection-title">退出原因与已实现盈亏</h3>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr><th>退出原因</th><th>卖出尝试</th><th>成交退出</th><th>未成交</th><th>盈利次数</th><th>胜率</th><th>已实现盈亏</th></tr>
                    </thead>
                    <tbody>
                      {backtestResult.exit_attribution.map((item) => (
                        <tr key={item.signal_reason ?? "unattributed"}>
                          <td>{item.signal_reason ?? "未标注"}</td>
                          <td>{item.sell_order_count}</td>
                          <td>{item.filled_exit_count}</td>
                          <td>{item.unfilled_exit_count}</td>
                          <td>{item.profitable_exit_count}</td>
                          <td>{formatPercentText(item.win_rate_pct)}</td>
                          <td>{formatMoney(item.total_realized_pnl)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
            {backtestResult.warnings.length > 0 && (
              <div className="subtle-note risk-text">
                数据质量警告：{backtestResult.warnings.join(" · ")}
              </div>
            )}
            <details className="subtle-note">
              <summary>查看回测假设与限制</summary>
              <ul>{backtestResult.assumptions.map((item) => <li key={item}>{item}</li>)}</ul>
            </details>
          </>
        )}
        {costSensitivityError && <div className="error-strip">{costSensitivityError}</div>}
        {costSensitivityResult && (
          <>
            <h3 className="subsection-title">交易成本敏感性 · 相对基础成本配置</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>场景</th><th>佣金率</th><th>滑点（bp）</th><th>总费用</th><th>总收益</th><th>收益变化</th><th>费用变化</th></tr>
                </thead>
                <tbody>
                  {[costSensitivityResult.baseline, ...costSensitivityResult.scenarios].map((item) => (
                    <tr key={item.name}>
                      <td>{item.name === "base" ? "基础配置" : item.name}</td>
                      <td>{formatDecimalText(item.commission_rate, 5)}</td>
                      <td>{formatDecimalText(item.slippage_bps, 1)}</td>
                      <td>{formatMoney(item.metrics.total_fees)}</td>
                      <td>{formatPercentText(item.metrics.total_return_pct)}</td>
                      <td>{formatPercentText(item.delta_total_return_pct)}</td>
                      <td>{formatMoney(item.delta_total_fees)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="screen-summary">
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_cost_sensitivity_${costSensitivityResult.start_date}_${costSensitivityResult.end_date}.csv`,
                  ["场景", "佣金率", "最低佣金", "印花税率", "过户费率", "滑点 bp", "总费用", "总收益", "收益变化百分点", "费用变化"],
                  [costSensitivityResult.baseline, ...costSensitivityResult.scenarios].map((item) => [
                    item.name,
                    item.commission_rate,
                    item.minimum_commission,
                    item.stamp_tax_rate,
                    item.transfer_fee_rate,
                    item.slippage_bps,
                    item.metrics.total_fees,
                    item.metrics.total_return_pct,
                    item.delta_total_return_pct,
                    item.delta_total_fees,
                  ]),
                )}
              >
                导出成本场景 CSV
              </button>
            </div>
            <div className="subtle-note">
              成本场景复用相同点时信号和行情输入，每个场景独立从初始资金回放；收益变化单位为百分点，不是预测结果。
            </div>
            <details className="subtle-note">
              <summary>查看成本敏感性假设</summary>
              <ul>{costSensitivityResult.assumptions.map((item) => <li key={item}>{item}</li>)}</ul>
            </details>
          </>
        )}
        {walkForwardError && <div className="error-strip">{walkForwardError}</div>}
        {walkForwardResult && (
          <>
            <h3 className="subsection-title">Walk-forward 样本外验证</h3>
            <div className="screen-summary">
              <span>独立 OOS 窗口 {walkForwardResult.fold_count}</span>
              <span>数据截止 {walkForwardResult.data_asof}</span>
              <span>训练窗口 {walkForwardTrainSessions} 日</span>
              <span>测试窗口 {walkForwardTestSessions} 日</span>
              <span>滚动步长 {walkForwardStepSessions} 日</span>
            </div>
            <div className="metric-grid">
              <Metric label="拼接 OOS 总收益" value={formatPercentText(walkForwardResult.stitched_total_return_pct)} />
              <Metric label="拼接 OOS 最大回撤" value={formatPercentText(walkForwardResult.stitched_max_drawdown_pct)} />
              <Metric label="独立测试窗口" value={formatNumber(walkForwardResult.fold_count, 0)} />
            </div>
            <ReactECharts option={walkForwardEquityOption} style={{ height: 280 }} notMerge />
            <div className="screen-summary">
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_walk_forward_${backtestStartDate}_${backtestEndDate}.csv`,
                  ["Fold", "训练开始", "训练结束", "测试开始", "测试结束", "交易日数", "筛选次数", "候选信号", "OOS 收益", "最大回撤", "Sharpe", "基准指数", "基准超额"],
                  walkForwardResult.folds.map((fold) => [
                    fold.fold_number,
                    fold.train_start,
                    fold.train_end,
                    fold.test_start,
                    fold.test_end,
                    fold.session_count,
                    fold.screen_count,
                    fold.candidate_signal_count,
                    fold.metrics.total_return_pct,
                    fold.metrics.max_drawdown_pct,
                    fold.metrics.sharpe_ratio,
                    fold.benchmark_comparison.index_id,
                    fold.benchmark_comparison.excess_return_pct,
                  ]),
                )}
              >
                导出 OOS 窗口 CSV
              </button>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Fold</th><th>训练区间</th><th>测试区间</th><th>OOS 收益</th><th>最大回撤</th><th>Sharpe</th><th>基准超额</th></tr>
                </thead>
                <tbody>
                  {walkForwardResult.folds.map((fold) => (
                    <tr key={fold.fold_number}>
                      <td>{fold.fold_number}</td>
                      <td>{fold.train_start} — {fold.train_end}</td>
                      <td>{fold.test_start} — {fold.test_end}</td>
                      <td>{formatPercentText(fold.metrics.total_return_pct)}</td>
                      <td>{formatPercentText(fold.metrics.max_drawdown_pct)}</td>
                      <td>{formatDecimalText(fold.metrics.sharpe_ratio)}</td>
                      <td>{formatPercentText(fold.benchmark_comparison.excess_return_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <details className="subtle-note">
              <summary>查看 Walk-forward 假设与限制</summary>
              <ul>{walkForwardResult.assumptions.map((item) => <li key={item}>{item}</li>)}</ul>
            </details>
          </>
        )}
      </Panel>
      )}

      {activeModule === "playbook_paper" && (
      <Panel
        title="模拟交易与风控工作台"
        hint="虚拟账户 · A 股 T+1 与仓位风控 · 绝不连接券商实盘"
      >
        <div className="sample-upload">
          <label>新模拟账户名
            <input value={paperNewName} onChange={(e) => setPaperNewName(e.target.value)} />
          </label>
          <label>初始资金（元）
            <input inputMode="decimal" value={paperNewCash} onChange={(e) => setPaperNewCash(e.target.value)} />
          </label>
          <div className="toggle-row">
            <button type="button" disabled={paperBusy} onClick={() => void createPaperAccount()}>
              创建模拟账户
            </button>
            <button type="button" className="secondary-button" disabled={paperBusy} onClick={() => void loadPaperAccounts()}>
              刷新账户
            </button>
          </div>
          {paperAccounts.length > 0 && (
            <label>当前账户
              <select
                value={paperSelectedId}
                onChange={(e) => {
                  const id = e.target.value;
                  setPaperSelectedId(id);
                  void loadPaperAccounts(id);
                }}
              >
                {paperAccounts.map((acc) => (
                  <option key={acc.account_id} value={acc.account_id}>
                    {acc.name}（{acc.account_id}）
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        {paperMessage && <div className="subtle-note">{paperMessage}</div>}
        {paperSummary && (
          <>
            <div className="metric-grid" style={{ marginTop: 12 }}>
              <Metric label="总资产" value={formatMoney(paperSummary.total_equity)} detail={`收益率 ${formatPercentText(paperSummary.total_return_pct)}`} />
              <Metric label="可用现金" value={formatMoney(paperSummary.account.cash)} detail={`仓位占比 ${formatPercentText(paperSummary.exposure_pct)}`} />
              <Metric label="持仓市值" value={formatMoney(paperSummary.market_value)} detail={`已实现盈亏 ${formatMoney(paperSummary.account.realized_pnl_total)}`} />
              <Metric label="成交 / 拒单" value={`${paperSummary.filled_orders} / ${paperSummary.rejected_orders}`} detail={`累计费用 ${formatMoney(paperSummary.account.total_fees_paid)}`} />
            </div>
            <div className="sample-upload" style={{ marginTop: 14 }}>
              <label>证券代码
                <input value={paperOrderInst} onChange={(e) => setPaperOrderInst(e.target.value.toUpperCase())} />
              </label>
              <label>方向
                <select value={paperOrderSide} onChange={(e) => setPaperOrderSide(e.target.value as "buy" | "sell")}>
                  <option value="buy">买入</option>
                  <option value="sell">卖出</option>
                </select>
              </label>
              <label>数量（股）
                <input inputMode="numeric" value={paperOrderQty} onChange={(e) => setPaperOrderQty(e.target.value)} />
              </label>
              <label>模拟价格
                <input inputMode="decimal" value={paperOrderPrice} onChange={(e) => setPaperOrderPrice(e.target.value)} />
              </label>
              <label className="sample-wide">交易备注
                <input value={paperOrderNotes} onChange={(e) => setPaperOrderNotes(e.target.value)} placeholder="记录买入逻辑或退出计划" />
              </label>
              <button type="button" disabled={paperBusy} onClick={() => void submitPaperOrder()}>
                提交模拟委托（{tradeDate}）
              </button>
            </div>
            <h3 className="subsection-title">模拟持仓（{paperSummary.positions.length}）</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>代码</th><th>数量</th><th>成本均价</th><th>最新价</th><th>市值</th><th>浮盈亏</th><th>占比</th></tr>
                </thead>
                <tbody>
                  {paperSummary.positions.map((pos) => (
                    <tr key={pos.instrument_id}>
                      <td>{pos.instrument_id}</td>
                      <td>{pos.quantity}</td>
                      <td>{Number(pos.avg_cost).toFixed(2)}</td>
                      <td>{Number(pos.market_price).toFixed(2)}</td>
                      <td>{formatMoney(pos.market_value)}</td>
                      <td>{formatMoney(pos.unrealized_pnl)} ({formatPercentText(pos.unrealized_pnl_pct)})</td>
                      <td>{formatPercentText(pos.weight_pct)}</td>
                    </tr>
                  ))}
                  {paperSummary.positions.length === 0 && <tr><td colSpan={7}>暂无持仓。</td></tr>}
                </tbody>
              </table>
            </div>
            <h3 className="subsection-title">委托与风控日志（{paperOrders.length}）</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>日期</th><th>代码</th><th>方向</th><th>数量</th><th>价格</th><th>状态 / 原因</th><th>费用</th><th>已实现盈亏</th></tr>
                </thead>
                <tbody>
                  {paperOrders.map((ord) => (
                    <tr key={ord.order_id}>
                      <td>{ord.trade_date}</td>
                      <td>{ord.instrument_id}</td>
                      <td>{ord.side}</td>
                      <td>{ord.quantity}</td>
                      <td>{Number(ord.price).toFixed(2)}</td>
                      <td className={ord.status === "filled" ? "positive-cell" : "negative-cell"}>{ord.status === "filled" ? "成交" : `拒单: ${ord.reason ?? ""}`}</td>
                      <td>{ord.total_fees}</td>
                      <td>{ord.realized_pnl == null ? "—" : ord.realized_pnl}</td>
                    </tr>
                  ))}
                  {paperOrders.length === 0 && <tr><td colSpan={8}>暂无模拟委托记录。</td></tr>}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Panel>
      )}

      {activeModule === "backtest_patterns" && (
      <Panel title="个人 K 线图形样本库" hint="图片与反馈仅保存在本地">
        <form className="sample-upload" onSubmit={(event) => { void uploadSample(event); }}>
          <label className="file-picker">
            <span>选择图表（PNG / JPEG / WebP，最大 10 MB）</span>
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              onChange={(event) => setSampleFile(event.target.files?.[0] ?? null)}
            />
            <small>{sampleFile?.name ?? "尚未选择文件"}</small>
          </label>
          <label>反馈
            <select value={sampleLabel} onChange={(event) => setSampleLabel(event.target.value as typeof sampleLabel)}>
              <option value="preferred">喜欢</option>
              <option value="rejected">不喜欢</option>
              <option value="neutral">中性 / 待观察</option>
            </select>
          </label>
          <label>股票代码（可选）
            <input value={sampleInstrumentId} onChange={(event) => setSampleInstrumentId(event.target.value)} placeholder="例如 600000.SH" />
          </label>
          <label>图表日期（可选）
            <input type="date" value={sampleDate} onChange={(event) => setSampleDate(event.target.value)} />
          </label>
          <label className="sample-wide">标签（逗号分隔）
            <input value={sampleTags} onChange={(event) => setSampleTags(event.target.value)} placeholder="突破, 放量, 回踩" />
          </label>
          <label className="sample-wide">备注
            <input value={sampleNotes} onChange={(event) => setSampleNotes(event.target.value)} placeholder="记录喜欢或不喜欢的形态特征" />
          </label>
          <button type="submit" disabled={sampleBusy}>{sampleBusy ? "保存中…" : "保存图形样本"}</button>
          {sampleMessage && <span className="sample-message">{sampleMessage}</span>}
        </form>
        <div className="sample-grid">
          {data.samples.map((sample) => (
            <article className="sample-card" key={sample.sample_id}>
              <img src={sample.image_url} alt={sample.original_filename} loading="lazy" />
              <div className="sample-meta">
                <strong>{sample.instrument_id ?? "未关联股票"}</strong>
                <span>{sample.trade_date ?? "未标注日期"} · {sample.label === "preferred" ? "喜欢" : sample.label === "rejected" ? "不喜欢" : "待观察"}</span>
                {sample.notes && <small>{sample.notes}</small>}
                {sample.tags.length > 0 && <small>{sample.tags.join(" · ")}</small>}
                <div className="sample-actions">
                  <button type="button" onClick={() => void updateSampleLabel(sample.sample_id, "preferred")}>喜欢</button>
                  <button type="button" onClick={() => void updateSampleLabel(sample.sample_id, "rejected")}>不喜欢</button>
                  <button type="button" onClick={() => void updateSampleLabel(sample.sample_id, "neutral")}>中性</button>
                </div>
                <button
                  type="button"
                  className="sample-match-button"
                  disabled={patternBusyId === sample.sample_id || !sample.instrument_id || !sample.trade_date}
                  onClick={() => void findSampleMatches(sample)}
                >
                  {patternBusyId === sample.sample_id ? "匹配中…" : "查找历史相似形态"}
                </button>
                {patternResults[sample.sample_id] && (
                  <div className="pattern-matches">
                    <small>
                      扫描 {patternResults[sample.sample_id].candidates_scanned.toLocaleString("zh-CN")} 个候选窗口；
                      20 个交易日形态相似度（不是预测概率）
                    </small>
                    {patternResults[sample.sample_id].limitations.map((limitation) => (
                      <small key={limitation}>{limitation}</small>
                    ))}
                    {patternResults[sample.sample_id].matches.map((match) => (
                      <div className="pattern-match-row" key={`${match.instrument_id}-${match.end_date}`}>
                        <span>{match.name} ({match.instrument_id})</span>
                        <span>{match.start_date}—{match.end_date}</span>
                        <strong>{match.similarity_pct.toFixed(1)}%</strong>
                      </div>
                    ))}
                    {patternResults[sample.sample_id].matches.length === 0 && (
                      <small>当前截止时间内没有符合条件的连续历史窗口。</small>
                    )}
                  </div>
                )}
              </div>
            </article>
          ))}
          {data.samples.length === 0 && <div className="empty-state sample-empty">尚无图形样本。上传图表并标记反馈后，会出现在这里。</div>}
        </div>
        <div className="screen-summary">
          <button
            type="button"
            className="secondary-button"
            disabled={prefScanBusy}
            onClick={() => void runPreferenceScan()}
          >
            {prefScanBusy ? "偏好扫描中…" : "按个人偏好扫描全市场"}
          </button>
          {prefScanResult && (
            <>
              <span>可用喜欢样本 {prefScanResult.profile.usable_preferred_signatures}</span>
              <span>可用不喜欢样本 {prefScanResult.profile.usable_rejected_signatures}</span>
              <span>扫描窗口 {prefScanResult.candidates_scanned}</span>
            </>
          )}
        </div>
        {prefScanError && <div className="error-strip">{prefScanError}</div>}
        {prefScanResult && prefScanResult.matches.length > 0 && (
          <div className="table-wrap" style={{ marginBottom: 14 }}>
            <table>
              <thead>
                <tr><th>股票</th><th>窗口区间</th><th>最高喜欢相似度</th><th>最高不喜欢相似度</th><th>净偏好分</th><th>操作</th></tr>
              </thead>
              <tbody>
                {prefScanResult.matches.map((m) => (
                  <tr key={m.instrument_id}>
                    <td><strong>{m.name}</strong><small> {m.instrument_id}</small></td>
                    <td>{m.start_date}—{m.end_date}</td>
                    <td>{m.best_preferred_similarity_pct == null ? "—" : `${m.best_preferred_similarity_pct.toFixed(1)}%`}</td>
                    <td>{m.best_rejected_similarity_pct == null ? "—" : `${m.best_rejected_similarity_pct.toFixed(1)}%`}</td>
                    <td className={m.preference_score >= 0 ? "positive-cell" : "negative-cell"}>{m.preference_score.toFixed(2)}</td>
                    <td>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => {
                          void runTechnicalAnalysis(m.instrument_id);
                          document.getElementById("ta-workbench-anchor")?.scrollIntoView({ behavior: "smooth" });
                        }}
                      >
                        看K线
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="subtle-note">相似形态检索使用已关联股票的本地日线 OHLCV；未关联代码/日期的图片仍只作为人工样本保存。相似度是形态距离指标，不是未来收益预测。</div>
      </Panel>
      )}

      {activeModule === "ai_ops" && (
      <>
      <Panel
        title="Magpie 大模型复盘工作台"
        hint="OpenAI 兼容本地网关（默认 127.0.0.1:3425/v1）· 严格基于本地证据与已保存提示词"
      >
        <div className="sample-upload">
          <label>Magpie 网关地址
            <input value={magpieUrl} onChange={(e) => setMagpieUrl(e.target.value)} />
          </label>
          <label>复盘模型
            {magpieModels.length > 0 ? (
              <select value={magpieModel} onChange={(e) => setMagpieModel(e.target.value)}>
                {magpieModels.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            ) : (
              <input value={magpieModel} onChange={(e) => setMagpieModel(e.target.value)} placeholder="留空自动选首个可用模型" />
            )}
          </label>
          <label>复盘模式
            <select value={magpieReviewType} onChange={(e) => setMagpieReviewType(e.target.value as "daily_market" | "stock_deep")}>
              <option value="daily_market">每日大盘与扫描复盘</option>
              <option value="stock_deep">个股深度复盘</option>
            </select>
          </label>
          {magpieReviewType === "stock_deep" && (
            <label>标的股票代码
              <input value={magpieInst} onChange={(e) => setMagpieInst(e.target.value.toUpperCase())} />
            </label>
          )}
          <label className="sample-wide">补充要求（可选）
            <input value={magpieCustom} onChange={(e) => setMagpieCustom(e.target.value)} placeholder="例如：重点分析成交量变化与明日防回撤条件" />
          </label>
          <div className="toggle-row">
            <button type="button" className="secondary-button" disabled={magpieBusy} onClick={() => void probeMagpie()}>
              探测 Magpie 模型
            </button>
            <button type="button" disabled={magpieBusy} onClick={() => void runMagpieLlmReview()}>
              {magpieBusy ? "复盘生成中…" : "执行大模型复盘"}
            </button>
          </div>
        </div>
        {magpieMessage && <div className="subtle-note">{magpieMessage}</div>}
        {magpieResult && (
          <details open className="subtle-note">
            <summary>复盘结果：{magpieResult.saved_filename}（{magpieResult.model} · 提示词 {magpieResult.prompt_name}）</summary>
            <pre style={{ whiteSpace: "pre-wrap", fontSize: 12, color: "#e0eaf3", background: "#121c26", padding: 14, borderRadius: 8, overflowX: "auto", lineHeight: 1.6 }}>
              {magpieResult.markdown_content}
            </pre>
          </details>
        )}
        {magpiePrompts.length > 0 && (
          <details className="subtle-note">
            <summary>查看已保存的复盘提示词模板（{magpiePrompts.length} 份）</summary>
            {magpiePrompts.map((p) => (
              <div key={p.name} style={{ marginTop: 8 }}>
                <strong>{p.name}</strong>（{p.source}）
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 11, color: "#a8bacb", background: "#111a23", padding: 10, borderRadius: 6 }}>{p.content}</pre>
              </div>
            ))}
          </details>
        )}
      </Panel>

      <Panel title="每日自动研报与运营中心" hint="本地生成 · 历史归档 · 定时脚本可配合计划任务">
        <div className="screen-summary">
          <button type="button" disabled={dailyOpsBusy} onClick={() => void generateDailyOpsReport()}>
            {dailyOpsBusy ? "生成中…" : `生成每日综合研报（${tradeDate}）`}
          </button>
          <button type="button" className="secondary-button" onClick={() => void loadDailyReports()}>
            刷新日报列表
          </button>
          {dailyOpsMessage && <span>{dailyOpsMessage}</span>}
        </div>
        {dailyReports.length > 0 && (
          <div className="table-wrap" style={{ marginBottom: 12 }}>
            <table>
              <thead>
                <tr><th>日报文件</th><th>交易日</th><th>大小(字节)</th><th>操作</th></tr>
              </thead>
              <tbody>
                {dailyReports.map((item) => (
                  <tr key={item.filename}>
                    <td>{item.filename}</td>
                    <td>{item.trade_date}</td>
                    <td>{item.size_bytes.toLocaleString("zh-CN")}</td>
                    <td>
                      <button type="button" className="secondary-button" onClick={() => void openDailyReport(item.filename)}>
                        预览
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {selectedDailyReport && (
          <details open className="subtle-note">
            <summary>日报预览：{selectedDailyReport.filename}</summary>
            <pre style={{ whiteSpace: "pre-wrap", fontSize: 11, color: "#cddbe7", background: "#121c26", padding: 12, borderRadius: 8, overflowX: "auto" }}>
              {selectedDailyReport.markdown_content}
            </pre>
          </details>
        )}
      </Panel>

      <Panel title="数据资产与质量" hint="本地 DuckDB · 只读概览">
        <div className="asset-summary">
          <div><span>日线起始日期</span><strong>{data.summary?.daily_bars_start ?? "—"}</strong></div>
          <div><span>日线最新日期</span><strong>{data.summary?.daily_bars_end ?? "—"}</strong></div>
          <div><span>数据库位置</span><strong className="path-value">{data.summary?.database_path ?? "尚未初始化"}</strong></div>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>数据表</th><th>记录数</th></tr></thead>
            <tbody>
              {Object.entries(rowCounts).map(([name, count]) => (
                <tr key={name}><td>{name}</td><td>{count.toLocaleString("zh-CN")}</td></tr>
              ))}
              {Object.keys(rowCounts).length === 0 && <tr><td colSpan={2}>存储未初始化或 API 暂不可用</td></tr>}
            </tbody>
          </table>
        </div>
      </Panel>
      </>
      )}

      <footer>
        Agu 是研究与分析工具，不执行自动交易。数据源许可、历史规则完整性和市场覆盖率须在生产使用前单独验收。
      </footer>
        </div>
      </div>
    </main>
  );
}
