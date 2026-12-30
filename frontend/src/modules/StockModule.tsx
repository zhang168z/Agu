import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  getJson,
  postJson,
  type FundamentalSnapshotResult,
  type TechnicalAnalysisResult,
  type WatchlistItem,
  type WatchlistTier,
} from "../api";
import { EChart } from "../components/EChart";
import { Metric } from "../components/Metric";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";
import {
  formatDecimalText,
  formatMoney,
  formatNumber,
  formatPercentText,
  fundamentalFlagLabel,
  fundamentalProfileLabel,
} from "../format";

export function StockModule() {
  const {
    tradeDate,
    asofMode,
    asofDate,
    asofTime,
    indexId,
    resolveAsof,
    summary,
    activeInstrument,
    selectInstrument,
    refreshTick,
  } = useWorkbench();

  const [taInstrumentId, setTaInstrumentId] = useState(activeInstrument || "600519.SH");
  const [taBenchmarkId, setTaBenchmarkId] = useState(indexId || "000300.SH");
  const [taLookback, setTaLookback] = useState("120");
  const [taSubchart, setTaSubchart] = useState<"MACD" | "KDJ">("MACD");
  const [taShowBoll, setTaShowBoll] = useState(false);
  const [taBusy, setTaBusy] = useState(false);
  const [taResult, setTaResult] = useState<TechnicalAnalysisResult | null>(null);
  const [taError, setTaError] = useState("");
  const [taUsedAsof, setTaUsedAsof] = useState("");

  const [fundamentalInstrumentId, setFundamentalInstrumentId] = useState(activeInstrument || "");
  const [fundamentalSource, setFundamentalSource] = useState("");
  const [fundamentalBusy, setFundamentalBusy] = useState(false);
  const [fundamentalResult, setFundamentalResult] = useState<FundamentalSnapshotResult | null>(null);
  const [fundamentalError, setFundamentalError] = useState("");
  const [wlTier, setWlTier] = useState<WatchlistTier>("leader");
  const [wlMessage, setWlMessage] = useState("");

  const taAbortRef = useRef<AbortController | null>(null);
  const fundAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (summary?.financial_sources?.length === 1 && !fundamentalSource) {
      setFundamentalSource(summary.financial_sources[0]);
    }
  }, [summary?.financial_sources, fundamentalSource]);

  const runTechnicalAnalysis = useCallback(async (overrideInstrument?: string) => {
    const targetInstrument = (overrideInstrument ?? taInstrumentId).trim().toUpperCase();
    if (!targetInstrument) {
      setTaError("请输入证券代码，例如 600519.SH。");
      setTaResult(null);
      return;
    }
    if (overrideInstrument) {
      setTaInstrumentId(targetInstrument);
      setFundamentalInstrumentId(targetInstrument);
      setFundamentalResult(null);
      setFundamentalError("");
    }
    taAbortRef.current?.abort();
    const controller = new AbortController();
    taAbortRef.current = controller;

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
        controller.signal,
      );
      if (!controller.signal.aborted) setTaResult(result);
    } catch (error) {
      if ((error as Error)?.name === "AbortError") return;
      if (!controller.signal.aborted) {
        setTaResult(null);
        setTaError(error instanceof Error ? error.message : "技术分析请求失败。");
      }
    } finally {
      if (!controller.signal.aborted) setTaBusy(false);
    }
  }, [taInstrumentId, taBenchmarkId, taLookback, tradeDate, resolveAsof]);

  // Sync activeInstrument & re-run on global date/asof/refresh changes.
  useEffect(() => {
    if (!activeInstrument) return;
    setTaInstrumentId(activeInstrument);
    setFundamentalInstrumentId(activeInstrument);
    setFundamentalResult(null);
    setFundamentalError("");
    void runTechnicalAnalysis(activeInstrument);
    return () => {
      taAbortRef.current?.abort();
      fundAbortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeInstrument, tradeDate, asofMode, asofDate, asofTime, refreshTick]);

  const runFundamentalAnalysis = async () => {
    const clean = fundamentalInstrumentId.trim().toUpperCase();
    if (!clean) {
      setFundamentalError("请输入证券代码。");
      setFundamentalResult(null);
      return;
    }
    fundAbortRef.current?.abort();
    const controller = new AbortController();
    fundAbortRef.current = controller;
    setFundamentalBusy(true);
    setFundamentalError("");
    const query = new URLSearchParams({
      instrument_id: clean,
      asof: resolveAsof(),
    });
    if (fundamentalSource.trim()) {
      query.set("source", fundamentalSource.trim());
    }
    try {
      const result = await getJson<FundamentalSnapshotResult>(
        `/api/v1/market-data/fundamentals/analysis/asof?${query.toString()}`,
        controller.signal,
      );
      if (!controller.signal.aborted) setFundamentalResult(result);
    } catch (error) {
      if ((error as Error)?.name === "AbortError") return;
      if (!controller.signal.aborted) {
        setFundamentalResult(null);
        setFundamentalError(error instanceof Error ? error.message : "基本面分析失败。");
      }
    } finally {
      if (!controller.signal.aborted) setFundamentalBusy(false);
    }
  };

  const addToWatchlist = async () => {
    const clean = (taResult?.instrument_id ?? taInstrumentId).trim().toUpperCase();
    if (!clean) return;
    setWlMessage("");
    try {
      await postJson<WatchlistItem>("/api/v1/workbench/watchlists", {
        tier: wlTier,
        instrument_id: clean,
        notes: `${tradeDate} 个股工作台添加`,
      });
      setWlMessage(`已将 ${clean} 加入自选池`);
    } catch (err) {
      setWlMessage(err instanceof Error ? err.message : "加入自选池失败。");
    }
  };

  // Single 3-grid ECharts option so K-line, volume, and MACD/KDJ share crosshair & dataZoom.
  const combinedOption = useMemo<EChartsOption>(() => {
    const pts = taResult?.series ?? [];
    const dates = pts.map((p) => p.trade_date);
    const markLines = [
      ...(taResult?.support_levels ?? []).map((lvl) => ({
        yAxis: lvl.price,
        name: `支撑 ${lvl.basis}`,
        lineStyle: { color: "#49b882", type: "dashed" as const, width: 1 },
        label: { position: "insideEndTop" as const, formatter: `支撑 ${lvl.price.toFixed(2)}`, color: "#72d5a2" },
      })),
      ...(taResult?.resistance_levels ?? []).map((lvl) => ({
        yAxis: lvl.price,
        name: `压力 ${lvl.basis}`,
        lineStyle: { color: "#e25d5d", type: "dashed" as const, width: 1 },
        label: { position: "insideEndTop" as const, formatter: `压力 ${lvl.price.toFixed(2)}`, color: "#f08c8c" },
      })),
    ];
    const overlaySeries: EChartsOption["series"] = [
      {
        name: "K线",
        type: "candlestick",
        xAxisIndex: 0,
        yAxisIndex: 0,
        data: pts.map((p) => [p.open, p.close, p.low, p.high]),
        itemStyle: {
          color: "#e25d5d",
          color0: "#49b882",
          borderColor: "#e25d5d",
          borderColor0: "#49b882",
        },
        markLine: { symbol: "none", silent: true, data: markLines },
      },
      { name: "MA5", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1.2 }, data: pts.map((p) => p.ma5) },
      { name: "MA10", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1.2 }, data: pts.map((p) => p.ma10) },
      { name: "MA20", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1.4 }, data: pts.map((p) => p.ma20) },
      { name: "MA60", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: true, lineStyle: { width: 1.4 }, data: pts.map((p) => p.ma60) },
    ];
    if (taShowBoll) {
      overlaySeries.push(
        { name: "BOLL上轨", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, lineStyle: { width: 1, type: "dashed", color: "#9c88ff" }, data: pts.map((p) => p.boll_upper) },
        { name: "BOLL下轨", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, lineStyle: { width: 1, type: "dashed", color: "#9c88ff" }, data: pts.map((p) => p.boll_lower) },
      );
    }
    const oscSeries: EChartsOption["series"] = taSubchart === "MACD"
      ? [
          {
            name: "MACD柱",
            type: "bar",
            xAxisIndex: 2,
            yAxisIndex: 2,
            data: pts.map((p) => ({
              value: p.macd_hist,
              itemStyle: { color: (p.macd_hist ?? 0) >= 0 ? "#e25d5d" : "#49b882" },
            })),
          },
          { name: "DIF", type: "line", xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.3, color: "#f6c95e" }, data: pts.map((p) => p.macd_dif) },
          { name: "DEA", type: "line", xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.3, color: "#5ec2f6" }, data: pts.map((p) => p.macd_dea) },
        ]
      : [
          { name: "K", type: "line", xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.3, color: "#f6c95e" }, data: pts.map((p) => p.kdj_k) },
          { name: "D", type: "line", xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.3, color: "#5ec2f6" }, data: pts.map((p) => p.kdj_d) },
          { name: "J", type: "line", xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.2, color: "#d48cf5" }, data: pts.map((p) => p.kdj_j) },
        ];
    return {
      animation: false,
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      legend: { top: 0, textStyle: { color: "#9aa8b8", fontSize: 11 } },
      grid: [
        { left: 60, right: 24, top: 34, height: "48%" },
        { left: 60, right: 24, top: "57%", height: "14%" },
        { left: 60, right: 24, top: "75%", height: "16%" },
      ],
      xAxis: [
        { type: "category", gridIndex: 0, data: dates, boundaryGap: true, axisLabel: { show: false }, axisLine: { lineStyle: { color: "#344354" } } },
        { type: "category", gridIndex: 1, data: dates, boundaryGap: true, axisLabel: { show: false }, axisLine: { lineStyle: { color: "#344354" } } },
        { type: "category", gridIndex: 2, data: dates, boundaryGap: true, axisLabel: { color: "#9aa8b8" }, axisLine: { lineStyle: { color: "#344354" } } },
      ],
      yAxis: [
        { gridIndex: 0, scale: true, axisLabel: { color: "#9aa8b8" }, splitLine: { lineStyle: { color: "#263544" } } },
        { gridIndex: 1, scale: true, splitNumber: 2, axisLabel: { color: "#9aa8b8", fontSize: 10 }, splitLine: { lineStyle: { color: "#263544" } } },
        { gridIndex: 2, scale: true, splitNumber: 2, axisLabel: { color: "#9aa8b8", fontSize: 10 }, splitLine: { lineStyle: { color: "#263544" } } },
      ],
      dataZoom: [
        { type: "inside", xAxisIndex: [0, 1, 2], start: 0, end: 100 },
        { type: "slider", xAxisIndex: [0, 1, 2], height: 18, bottom: 6, start: 0, end: 100 },
      ],
      series: [
        ...overlaySeries,
        {
          name: "成交量",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: pts.map((p) => ({
            value: p.volume,
            itemStyle: { color: p.close >= p.open ? "#b84a4a" : "#3a8f67" },
          })),
        },
        ...oscSeries,
      ],
    };
  }, [taResult, taShowBoll, taSubchart]);

  return (
    <>
      <div id="ta-workbench-anchor" />
      <Panel title="个股技术分析与形态诊断" hint="严格时点 OHLCV · 三图联动缩放 · 确定性指标与形态">
        <div className="sample-upload">
          <label>证券代码
            <input value={taInstrumentId} onChange={(e) => setTaInstrumentId(e.target.value.toUpperCase())} placeholder="例如 600519.SH" />
          </label>
          <label>相对强弱基准
            <input value={taBenchmarkId} onChange={(e) => setTaBenchmarkId(e.target.value.toUpperCase())} placeholder="000300.SH" />
          </label>
          <label>回溯交易日数
            <input inputMode="numeric" value={taLookback} onChange={(e) => setTaLookback(e.target.value)} />
          </label>
          <div className="toggle-row">
            <button type="button" disabled={taBusy} onClick={() => void runTechnicalAnalysis()}>
              {taBusy ? "计算中…" : "分析个股"}
            </button>
          </div>
        </div>
        <div className="quick-chips">
          <span>快捷标的：</span>
          {["600519.SH", "000001.SZ", "300750.SZ", "002594.SZ", "920566.BJ"].map((code) => (
            <button key={code} type="button" onClick={() => selectInstrument(code)}>
              {code}
            </button>
          ))}
          <button type="button" className={taSubchart === "MACD" ? "active-chip" : ""} onClick={() => setTaSubchart("MACD")}>
            副图：MACD
          </button>
          <button type="button" className={taSubchart === "KDJ" ? "active-chip" : ""} onClick={() => setTaSubchart("KDJ")}>
            副图：KDJ
          </button>
          <button type="button" className={taShowBoll ? "active-chip" : ""} onClick={() => setTaShowBoll((prev) => !prev)}>
            {taShowBoll ? "隐藏布林带" : "显示布林带"}
          </button>
          <select value={wlTier} onChange={(e) => setWlTier(e.target.value as WatchlistTier)} style={{ height: 28, borderRadius: 6, background: "#15212c", color: "#e8eef5", border: "1px solid #344657", padding: "0 6px" }}>
            <option value="leader">龙头核心</option>
            <option value="pullback">回踩观察</option>
            <option value="holding">当前持仓</option>
            <option value="blacklist">排雷黑名单</option>
          </select>
          <button type="button" onClick={() => void addToWatchlist()}>+加入自选</button>
          {wlMessage && <span className="snapshot-status">{wlMessage}</span>}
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
                <EChart option={combinedOption} style={{ height: 520, marginTop: 14 }} notMerge />
                <h3 className="subsection-title">确定性形态与技术信号（{taResult.signals.length}）</h3>
                {taResult.signals.length > 0 ? (
                  <div className="signal-list">
                    {taResult.signals.map((sig) => (
                      <div key={sig.code} className={`signal-badge signal-${sig.direction}`} title={JSON.stringify(sig.evidence)}>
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
              <div className="subtle-note risk-text">数据质量提示：{taResult.warnings.join(" · ")}</div>
            )}
            <div className="subtle-note">{taResult.disclaimer}</div>
          </>
        )}
      </Panel>

      <Panel title="基本面质量诊断" hint="财报公告/入库时点约束 · 风险提示，不是估值或买卖评级">
        <div className="sample-upload">
          <label>证券代码
            <input value={fundamentalInstrumentId} onChange={(e) => setFundamentalInstrumentId(e.target.value.toUpperCase())} placeholder="例如 600000.SH" />
          </label>
          <label>数据源标识
            <select value={fundamentalSource} onChange={(e) => setFundamentalSource(e.target.value)}>
              <option value="">自动选择</option>
              {(summary?.financial_sources ?? []).map((src) => (
                <option key={src} value={src}>{src}</option>
              ))}
            </select>
          </label>
          <button type="button" className="secondary-button" disabled={fundamentalBusy} onClick={() => void runFundamentalAnalysis()}>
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
              <Metric label="TTM 营业收入" value={formatMoney(fundamentalResult.revenue_ttm)} detail={`同比 ${formatPercentText(fundamentalResult.revenue_yoy_pct)}`} />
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
              <Metric label="资产负债率" value={formatPercentText(fundamentalResult.debt_to_asset_pct)} detail={`ROE ${formatPercentText(fundamentalResult.roe_pct)}`} />
              <Metric label="毛利率" value={formatPercentText(fundamentalResult.gross_margin_pct)} detail={`净利率 ${formatPercentText(fundamentalResult.net_margin_pct)}`} />
            </div>
            <div className="subtle-note">
              {fundamentalResult.quality_flags.length > 0
                ? <>规则风险提示：{fundamentalResult.quality_flags.map(fundamentalFlagLabel).join(" · ")}</>
                : "当前可用数据未触发已定义的规则风险项；这不代表公司没有风险。"}
            </div>
            {fundamentalResult.warnings.length > 0 && (
              <details className="subtle-note">
                <summary>查看数据质量警告</summary>
                <ul>{fundamentalResult.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
              </details>
            )}
          </>
        )}
      </Panel>
    </>
  );
}
