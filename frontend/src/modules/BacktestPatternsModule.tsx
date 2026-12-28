import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import type { EChartsOption } from "echarts";
import ReactECharts from "echarts-for-react";
import {
  getJson,
  patchJson,
  postJson,
  type ChartSample,
  type ChartSampleList,
  type CostSensitivityResult,
  type PatternPreferenceScanResult,
  type SimilarPatternResult,
  type TechnicalMomentumBacktestResult,
  type WalkForwardBacktestResult,
} from "../api";
import { Metric } from "../components/Metric";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";
import {
  downloadCsv,
  formatDecimalText,
  formatMoney,
  formatNumber,
  formatPercentText,
  monthsBefore,
  shanghaiToday,
} from "../format";

export function BacktestPatternsModule() {
  const { tradeDate, resolveAsof, summary, selectInstrument } = useWorkbench();

  const [backtestStartDate, setBacktestStartDate] = useState(() => monthsBefore(shanghaiToday(), 12));
  const [backtestEndDate, setBacktestEndDate] = useState(shanghaiToday);
  const [backtestInitialCash, setBacktestInitialCash] = useState("1000000");
  const [backtestIndexId, setBacktestIndexId] = useState("000300.SH");
  const [backtestExchanges, setBacktestExchanges] = useState<string[]>(() => summary?.calendar_exchanges ?? []);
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

  const [samples, setSamples] = useState<ChartSample[]>([]);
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

  useEffect(() => {
    if (summary?.calendar_exchanges && backtestExchanges.length === 0) {
      setBacktestExchanges(summary.calendar_exchanges);
    }
  }, [summary?.calendar_exchanges, backtestExchanges.length]);

  const loadSamples = useCallback(async () => {
    try {
      const res = await getJson<ChartSampleList>("/api/v1/patterns/samples?limit=50");
      setSamples(res.items);
    } catch (err) {
      setSampleMessage(err instanceof Error ? err.message : "图形样本加载失败。");
    }
  }, []);

  useEffect(() => {
    void loadSamples();
  }, [loadSamples]);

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
      setWalkForwardError(error instanceof Error ? error.message : "Walk-forward 回测失败。");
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
            { name: "压力成本", commission_rate: "0.0006", slippage_bps: "30" },
          ],
        },
      );
      setCostSensitivityResult(result);
    } catch (error) {
      setCostSensitivityResult(null);
      setCostSensitivityError(error instanceof Error ? error.message : "成本敏感性分析失败。");
    } finally {
      setCostSensitivityBusy(false);
    }
  };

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
      setSamples((prev) => [sample, ...prev]);
      setSampleFile(null);
      setSampleNotes("");
      setSampleMessage("图形样本已保存在本地。");
    } catch (error) {
      setSampleMessage(error instanceof Error ? error.message : "上传失败。");
    } finally {
      setSampleBusy(false);
    }
  };

  const updateSampleLabel = async (sampleId: string, label: "preferred" | "rejected" | "neutral") => {
    try {
      const updated = await patchJson<ChartSample>(`/api/v1/patterns/samples/${sampleId}`, { label });
      setSamples((prev) => prev.map((s) => (s.sample_id === sampleId ? updated : s)));
    } catch (error) {
      setSampleMessage(error instanceof Error ? error.message : "反馈更新失败。");
    }
  };

  const findSampleMatches = async (sample: ChartSample) => {
    if (!sample.instrument_id || !sample.trade_date) {
      setSampleMessage("相似形态检索需要样本关联股票代码和图表日期。");
      return;
    }
    setPatternBusyId(sample.sample_id);
    setSampleMessage("");
    try {
      const result = await getJson<SimilarPatternResult>(
        `/api/v1/patterns/samples/${sample.sample_id}/similar?asof=${encodeURIComponent(resolveAsof())}&lookback_sessions=120&limit=10`,
      );
      setPatternResults((prev) => ({ ...prev, [sample.sample_id]: result }));
    } catch (error) {
      setSampleMessage(error instanceof Error ? error.message : "相似形态检索失败。");
    } finally {
      setPatternBusyId(null);
    }
  };

  const runPreferenceScan = async () => {
    setPrefScanBusy(true);
    setPrefScanError("");
    try {
      const result = await getJson<PatternPreferenceScanResult>(
        `/api/v1/patterns/preference-scan?trade_date=${tradeDate}&asof=${encodeURIComponent(resolveAsof())}&limit=20`,
      );
      setPrefScanResult(result);
    } catch (error) {
      setPrefScanResult(null);
      setPrefScanError(error instanceof Error ? error.message : "偏好扫描失败。");
    } finally {
      setPrefScanBusy(false);
    }
  };

  const backtestEquityOption = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis" },
    grid: { left: 64, right: 24, top: 24, bottom: 42 },
    xAxis: { type: "category", data: backtestResult?.equity_curve.map((p) => p.trade_date) ?? [], axisLabel: { color: "#9aa8b8" }, axisLine: { lineStyle: { color: "#344354" } } },
    yAxis: { type: "value", axisLabel: { color: "#9aa8b8" }, splitLine: { lineStyle: { color: "#263544" } } },
    series: [{ type: "line", name: "组合净值", showSymbol: false, connectNulls: false, data: backtestResult?.equity_curve.map((p) => (p.equity == null ? null : Number(p.equity))) ?? [] }],
  }), [backtestResult]);

  const walkForwardEquityOption = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis" },
    grid: { left: 64, right: 24, top: 24, bottom: 42 },
    xAxis: { type: "category", data: walkForwardResult?.stitched_equity_curve.map((p) => p.trade_date) ?? [], axisLabel: { color: "#9aa8b8" }, axisLine: { lineStyle: { color: "#344354" } } },
    yAxis: { type: "value", axisLabel: { color: "#9aa8b8" }, splitLine: { lineStyle: { color: "#263544" } } },
    series: [{ type: "line", name: "拼接 OOS 净值指数", showSymbol: false, connectNulls: false, data: walkForwardResult?.stitched_equity_curve.map((p) => (p.equity_index == null ? null : Number(p.equity_index))) ?? [] }],
  }), [walkForwardResult]);

  return (
    <>
      <Panel title="技术策略回测与基准比较" hint="点时信号 · T+1 执行 · 风险退出 · 不连接券商">
        <div className="sample-upload">
          <label>回测开始日
            <input type="date" value={backtestStartDate} onChange={(e) => setBacktestStartDate(e.target.value)} />
          </label>
          <label>回测结束日
            <input type="date" value={backtestEndDate} onChange={(e) => setBacktestEndDate(e.target.value)} />
          </label>
          <label>初始资金（元）
            <input inputMode="decimal" value={backtestInitialCash} onChange={(e) => setBacktestInitialCash(e.target.value)} />
          </label>
          <label>基准指数代码
            <input value={backtestIndexId} onChange={(e) => setBacktestIndexId(e.target.value.toUpperCase())} placeholder="000300.SH" />
          </label>
          <div className="toggle-row" role="group" aria-label="回测交易所">
            {(summary?.calendar_exchanges ?? []).length === 0 ? (
              <span className="subtle-note">请先同步交易日历后再运行回测</span>
            ) : (
              (summary?.calendar_exchanges ?? []).map((ex) => (
                <label key={ex} style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                  <input
                    type="checkbox"
                    checked={backtestExchanges.includes(ex)}
                    onChange={(e) => {
                      setBacktestExchanges((prev) =>
                        e.target.checked ? [...prev, ex] : prev.filter((item) => item !== ex),
                      );
                    }}
                  />
                  {ex}
                </label>
              ))
            )}
          </div>
          <button type="button" disabled={backtestBusy || costSensitivityBusy || walkForwardBusy || backtestExchanges.length === 0} onClick={() => void runTechnicalBacktest()}>
            {backtestBusy ? "回测执行中…" : "运行技术策略回测"}
          </button>
          <button type="button" className="secondary-button" disabled={backtestBusy || costSensitivityBusy || walkForwardBusy || backtestExchanges.length === 0} onClick={() => void runCostSensitivity()}>
            {costSensitivityBusy ? "场景回放中…" : "运行成本敏感性分析"}
          </button>
          <label>训练窗口（交易日）
            <input inputMode="numeric" value={walkForwardTrainSessions} onChange={(e) => setWalkForwardTrainSessions(e.target.value)} />
          </label>
          <label>测试窗口（交易日）
            <input inputMode="numeric" value={walkForwardTestSessions} onChange={(e) => setWalkForwardTestSessions(e.target.value)} />
          </label>
          <label>滚动步长（交易日）
            <input inputMode="numeric" value={walkForwardStepSessions} onChange={(e) => setWalkForwardStepSessions(e.target.value)} />
          </label>
          <button type="button" className="secondary-button" disabled={backtestBusy || costSensitivityBusy || walkForwardBusy || backtestExchanges.length === 0} onClick={() => void runWalkForwardBacktest()}>
            {walkForwardBusy ? "OOS 窗口执行中…" : "运行 Walk-forward OOS"}
          </button>
        </div>
        <div className="subtle-note">
          默认参数：120 日指标预热、每 5 个交易日筛选、最多 10 只持仓、8% 固定止损、15% 移动止损、60 日最长持有、每 4 次候选筛选再平衡。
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
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_equity_${backtestResult.start_date}_${backtestResult.end_date}.csv`,
                  ["交易日", "现金", "持仓市值", "组合净值", "陈旧持仓数", "未定价持仓数"],
                  backtestResult.equity_curve.map((p) => [p.trade_date, p.cash, p.market_value, p.equity, p.stale_position_count, p.unpriced_position_count]),
                )}
              >
                导出净值 CSV
              </button>
              <button
                type="button"
                className="secondary-button"
                onClick={() => downloadCsv(
                  `agu_trades_${backtestResult.start_date}_${backtestResult.end_date}.csv`,
                  ["信号日", "执行日", "证券代码", "方向", "状态", "执行原因", "信号原因", "成交数量", "成交价格", "成交金额", "总费用", "已实现盈亏"],
                  backtestResult.trades.map((t) => [t.signal_date, t.execution_date, t.instrument_id, t.side, t.status, t.reason, t.signal_reason, t.filled_quantity, t.fill_price, t.gross_notional, t.total_fees, t.realized_pnl]),
                )}
              >
                导出成交 CSV
              </button>
            </div>
            <ReactECharts option={backtestEquityOption} style={{ height: 280 }} notMerge />
            <div className="metric-grid">
              <Metric label="策略总收益" value={formatPercentText(backtestResult.metrics.total_return_pct)} />
              <Metric label="年化收益" value={formatPercentText(backtestResult.metrics.annualized_return_pct)} />
              <Metric label="最大回撤" value={formatPercentText(backtestResult.metrics.max_drawdown_pct)} />
              <Metric label="Sharpe" value={formatDecimalText(backtestResult.metrics.sharpe_ratio)} />
              <Metric label="成交订单" value={formatNumber(backtestResult.metrics.filled_order_count, 0)} detail={`总订单 ${backtestResult.metrics.order_count}`} />
              <Metric label="总交易费用" value={formatMoney(backtestResult.metrics.total_fees)} />
              <Metric label="最终净值" value={formatMoney(backtestResult.metrics.final_equity)} />
              <Metric label="成交率" value={formatPercentText(backtestResult.metrics.fill_rate_pct)} />
            </div>
          </>
        )}
        {costSensitivityError && <div className="error-strip">{costSensitivityError}</div>}
        {costSensitivityResult && (
          <>
            <h3 className="subsection-title">交易成本敏感性</h3>
            <div className="table-wrap">
              <table>
                <thead><tr><th>场景</th><th>佣金率</th><th>滑点（bp）</th><th>总费用</th><th>总收益</th><th>收益变化</th><th>费用变化</th></tr></thead>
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
          </>
        )}
        {walkForwardError && <div className="error-strip">{walkForwardError}</div>}
        {walkForwardResult && (
          <>
            <h3 className="subsection-title">Walk-forward 样本外验证</h3>
            <div className="metric-grid">
              <Metric label="拼接 OOS 总收益" value={formatPercentText(walkForwardResult.stitched_total_return_pct)} />
              <Metric label="拼接 OOS 最大回撤" value={formatPercentText(walkForwardResult.stitched_max_drawdown_pct)} />
              <Metric label="独立测试窗口" value={formatNumber(walkForwardResult.fold_count, 0)} />
            </div>
            <ReactECharts option={walkForwardEquityOption} style={{ height: 280 }} notMerge />
            <div className="table-wrap">
              <table>
                <thead><tr><th>Fold</th><th>训练区间</th><th>测试区间</th><th>OOS 收益</th><th>最大回撤</th><th>Sharpe</th><th>基准超额</th></tr></thead>
                <tbody>
                  {walkForwardResult.folds.map((f) => (
                    <tr key={f.fold_number}>
                      <td>{f.fold_number}</td>
                      <td>{f.train_start} — {f.train_end}</td>
                      <td>{f.test_start} — {f.test_end}</td>
                      <td>{formatPercentText(f.metrics.total_return_pct)}</td>
                      <td>{formatPercentText(f.metrics.max_drawdown_pct)}</td>
                      <td>{formatDecimalText(f.metrics.sharpe_ratio)}</td>
                      <td>{formatPercentText(f.benchmark_comparison.excess_return_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Panel>

      <Panel title="个人 K 线图形样本库" hint="图片与反馈仅保存在本地">
        <form className="sample-upload" onSubmit={(e) => { void uploadSample(e); }}>
          <label className="file-picker">
            <span>选择图表（PNG / JPEG / WebP，最大 10 MB）</span>
            <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => setSampleFile(e.target.files?.[0] ?? null)} />
            <small>{sampleFile?.name ?? "尚未选择文件"}</small>
          </label>
          <label>反馈
            <select value={sampleLabel} onChange={(e) => setSampleLabel(e.target.value as typeof sampleLabel)}>
              <option value="preferred">喜欢</option>
              <option value="rejected">不喜欢</option>
              <option value="neutral">中性 / 待观察</option>
            </select>
          </label>
          <label>股票代码（可选）
            <input value={sampleInstrumentId} onChange={(e) => setSampleInstrumentId(e.target.value)} placeholder="例如 600000.SH" />
          </label>
          <label>图表日期（可选）
            <input type="date" value={sampleDate} onChange={(e) => setSampleDate(e.target.value)} />
          </label>
          <label className="sample-wide">标签（逗号分隔）
            <input value={sampleTags} onChange={(e) => setSampleTags(e.target.value)} placeholder="突破, 放量, 回踩" />
          </label>
          <label className="sample-wide">备注
            <input value={sampleNotes} onChange={(e) => setSampleNotes(e.target.value)} placeholder="记录喜欢或不喜欢的形态特征" />
          </label>
          <button type="submit" disabled={sampleBusy}>{sampleBusy ? "保存中…" : "保存图形样本"}</button>
          {sampleMessage && <span className="sample-message">{sampleMessage}</span>}
        </form>
        <div className="sample-grid">
          {samples.map((sample) => (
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
                <button type="button" className="sample-match-button" disabled={patternBusyId === sample.sample_id || !sample.instrument_id || !sample.trade_date} onClick={() => void findSampleMatches(sample)}>
                  {patternBusyId === sample.sample_id ? "匹配中…" : "查找历史相似形态"}
                </button>
                {patternResults[sample.sample_id] && (
                  <div className="pattern-matches">
                    <small>扫描 {patternResults[sample.sample_id].candidates_scanned.toLocaleString("zh-CN")} 个候选窗口</small>
                    {patternResults[sample.sample_id].matches.map((match) => (
                      <div className="pattern-match-row" key={`${match.instrument_id}-${match.end_date}`}>
                        <span>{match.name} ({match.instrument_id})</span>
                        <span>{match.start_date}—{match.end_date}</span>
                        <strong>{match.similarity_pct.toFixed(1)}%</strong>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </article>
          ))}
          {samples.length === 0 && <div className="empty-state sample-empty">尚无图形样本。上传图表并标记反馈后，会出现在这里。</div>}
        </div>
        <div className="screen-summary">
          <button type="button" className="secondary-button" disabled={prefScanBusy} onClick={() => void runPreferenceScan()}>
            {prefScanBusy ? "偏好扫描中…" : "按个人偏好扫描全市场"}
          </button>
          {prefScanResult && (
            <>
              <span>喜欢样本 {prefScanResult.profile.usable_preferred_signatures}</span>
              <span>不喜欢样本 {prefScanResult.profile.usable_rejected_signatures}</span>
              <span>扫描窗口 {prefScanResult.candidates_scanned}</span>
            </>
          )}
        </div>
        {prefScanError && <div className="error-strip">{prefScanError}</div>}
        {prefScanResult && prefScanResult.matches.length > 0 && (
          <div className="table-wrap" style={{ marginBottom: 14 }}>
            <table>
              <thead><tr><th>股票</th><th>窗口区间</th><th>最高喜欢相似度</th><th>最高不喜欢相似度</th><th>净偏好分</th><th>操作</th></tr></thead>
              <tbody>
                {prefScanResult.matches.map((m) => (
                  <tr key={m.instrument_id}>
                    <td><strong>{m.name}</strong><small> {m.instrument_id}</small></td>
                    <td>{m.start_date}—{m.end_date}</td>
                    <td>{m.best_preferred_similarity_pct == null ? "—" : `${m.best_preferred_similarity_pct.toFixed(1)}%`}</td>
                    <td>{m.best_rejected_similarity_pct == null ? "—" : `${m.best_rejected_similarity_pct.toFixed(1)}%`}</td>
                    <td className={m.preference_score >= 0 ? "positive-cell" : "negative-cell"}>{m.preference_score.toFixed(2)}</td>
                    <td>
                      <button type="button" className="secondary-button" onClick={() => selectInstrument(m.instrument_id)}>
                        看K线
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}
