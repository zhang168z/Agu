import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getJson, postJson, type MarketDataSummary } from "./api";
import { resolveAsofValue, type AsofMode } from "./asof";
import { WorkbenchNav, type WorkbenchModule } from "./components/WorkbenchNav";
import { WorkbenchContext } from "./context";
import { formatNumber, shanghaiToday } from "./format";
import { AiOpsModule } from "./modules/AiOpsModule";
import { MonitorModule } from "./modules/MonitorModule";
import { OverviewModule } from "./modules/OverviewModule";
import { ReviewModule } from "./modules/ReviewModule";
import { ScreeningModule } from "./modules/ScreeningModule";
import { StockModule } from "./modules/StockModule";

export default function App() {
  const [activeModule, setActiveModule] = useState<WorkbenchModule>("review");
  const [tradeDate, setTradeDate] = useState(shanghaiToday);
  const [asofMode, setAsofMode] = useState<AsofMode>("latest");
  const [asofDate, setAsofDate] = useState(shanghaiToday);
  const [asofTime, setAsofTime] = useState("15:30");
  const [indexId, setIndexId] = useState("000001.SH");
  const [activeInstrument, setActiveInstrument] = useState("600519.SH");
  const [summary, setSummary] = useState<MarketDataSummary | null>(null);
  const [summaryReady, setSummaryReady] = useState(false);
  const [autoLandedNotice, setAutoLandedNotice] = useState("");
  const [error, setError] = useState("");
  const [initBusy, setInitBusy] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const summaryAbortRef = useRef<AbortController | null>(null);

  const resolveAsof = useCallback(
    (): string => resolveAsofValue(asofMode, asofDate, asofTime),
    [asofMode, asofDate, asofTime],
  );

  const refreshSummary = useCallback(async () => {
    summaryAbortRef.current?.abort();
    const controller = new AbortController();
    summaryAbortRef.current = controller;
    try {
      const next = await getJson<MarketDataSummary>("/api/v1/market-data/summary", controller.signal);
      if (controller.signal.aborted) return;
      setSummary(next);
      setError("");
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      setError(`存储概览：${err instanceof Error ? err.message : "请求失败"}`);
    }
  }, []);

  const initializeStorage = useCallback(async () => {
    setInitBusy(true);
    setError("");
    try {
      await postJson<{ status: string }>("/api/v1/system/storage/initialize", {});
      await refreshSummary();
      setRefreshTick((t) => t + 1);
    } catch (err) {
      setError(`初始化失败：${err instanceof Error ? err.message : "请求异常"}`);
    } finally {
      setInitBusy(false);
    }
  }, [refreshSummary]);

  // One-shot mount auto-landing to latest available trade date.
  useEffect(() => {
    const controller = new AbortController();
    const initialDate = tradeDate;
    void (async () => {
      try {
        const next = await getJson<MarketDataSummary>("/api/v1/market-data/summary", controller.signal);
        if (controller.signal.aborted) return;
        setSummary(next);
        const latest = next.latest_trade_date ?? next.daily_bars_end ?? null;
        if (latest && latest !== initialDate) {
          setTradeDate(latest);
          setAsofDate(latest);
          setAutoLandedNotice(`当前交易日（${initialDate}）暂无行情，已自动定位至最新可用交易日 ${latest}。`);
        }
      } catch (err) {
        if ((err as Error)?.name === "AbortError") return;
        setError(`存储概览：${err instanceof Error ? err.message : "请求失败"}`);
      } finally {
        if (!controller.signal.aborted) setSummaryReady(true);
      }
    })();
    return () => {
      controller.abort();
      summaryAbortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selectInstrument = useCallback((instrumentId: string) => {
    const clean = instrumentId.trim().toUpperCase();
    if (!clean) return;
    setActiveInstrument(clean);
    setActiveModule("stock");
  }, []);

  const handleTradeDateChange = useCallback((nextDate: string) => {
    setTradeDate(nextDate);
    setAutoLandedNotice("");
    setAsofDate((prev) => (nextDate && prev > nextDate ? nextDate : prev));
  }, []);

  const ctxValue = useMemo(
    () => ({
      activeModule,
      setActiveModule,
      tradeDate,
      setTradeDate: handleTradeDateChange,
      asofMode,
      asofDate,
      asofTime,
      indexId,
      resolveAsof,
      summary,
      refreshSummary,
      activeInstrument,
      selectInstrument,
      refreshTick,
    }),
    [
      activeModule,
      tradeDate,
      handleTradeDateChange,
      asofMode,
      asofDate,
      asofTime,
      indexId,
      resolveAsof,
      summary,
      refreshSummary,
      activeInstrument,
      selectInstrument,
      refreshTick,
    ],
  );

  const showQueryBar = activeModule !== "monitor";
  const showPitControls = activeModule === "overview" || activeModule === "screening" || activeModule === "stock" || activeModule === "ai_ops";
  const isUninitialized = error.includes("尚未初始化");

  return (
    <WorkbenchContext.Provider value={ctxValue}>
      <main className="app-shell">
        <header className="topbar">
          <div>
            <div className="brand-mark">AGU <span>RESEARCH</span></div>
            <p>本地 A 股研究工作台</p>
          </div>
          <div className="local-only"><span className="status-dot" /> 本地研究 · 不自动交易</div>
        </header>

        <div className="workbench-layout">
          <WorkbenchNav active={activeModule} onSelect={setActiveModule} activeInstrument={activeInstrument} />
          <div className="workbench-content">
            <section className="hero">
              <div>
                <div className="eyebrow">MARKET OVERVIEW / POINT-IN-TIME</div>
                <h1>市场全景</h1>
                <p>所有指标按指定交易日与信息截止时间计算；缺失数据不自动填零。</p>
              </div>
              {showQueryBar && (
                <form
                  className="query-bar"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void refreshSummary();
                    setRefreshTick((t) => t + 1);
                  }}
                >
                  {showPitControls && (
                    <label>
                      查询模式
                      <div className="asof-mode-toggle" role="group" aria-label="查询模式">
                        <button type="button" className={asofMode === "latest" ? "active" : ""} onClick={() => setAsofMode("latest")}>日常复盘</button>
                        <button type="button" className={asofMode === "pit" ? "active" : ""} onClick={() => setAsofMode("pit")}>严格 PIT</button>
                      </div>
                    </label>
                  )}
                  <label>交易日<input type="date" value={tradeDate} onChange={(e) => handleTradeDateChange(e.target.value)} /></label>
                  {showPitControls && asofMode === "pit" && (
                    <>
                      <label>截止日期<input type="date" value={asofDate} onChange={(e) => setAsofDate(e.target.value)} /></label>
                      <label>截止时间<input type="time" value={asofTime} onChange={(e) => setAsofTime(e.target.value)} /></label>
                    </>
                  )}
                  {showPitControls && (
                    <label>基准指数<input value={indexId} onChange={(e) => setIndexId(e.target.value.toUpperCase())} /></label>
                  )}
                  <button type="submit">刷新数据</button>
                </form>
              )}
            </section>

            {autoLandedNotice && <div className="info-strip"><strong>自动定位</strong><span>{autoLandedNotice}</span></div>}
            {summary?.instrument_coverage?.is_sample_pool && (
              <div className="info-strip">
                <span className="scope-badge">样本池口径</span>
                <span>
                  当前日线覆盖 {summary.instrument_coverage.covered_daily_bar_instruments} / {summary.instrument_coverage.total_master_instruments} 只标的
                  （{summary.instrument_coverage.coverage_pct == null ? "—" : `${formatNumber(summary.instrument_coverage.coverage_pct)}%`}），仅反映已同步样本池。
                </span>
              </div>
            )}
            {(summary?.unknown_listing_date_count ?? 0) > 0 && (
              <div className="warning-strip">
                <strong>上市日期缺失</strong>
                <span>{summary?.unknown_listing_date_count} 只股票缺上市日期，已从证券池排除，请运行 Sync-FreeData.ps1 -SyncLifespans -SeedRules。</span>
              </div>
            )}
            {error && (
              <div className="error-strip" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                <span>{error}</span>
                <div style={{ display: "flex", gap: 8 }}>
                  {isUninitialized && (
                    <button type="button" onClick={() => void initializeStorage()} disabled={initBusy}>
                      {initBusy ? "初始化中…" : "初始化存储"}
                    </button>
                  )}
                  <button type="button" className="secondary-button" onClick={() => void refreshSummary()}>
                    重试
                  </button>
                </div>
              </div>
            )}

            {activeModule === "review" && (summaryReady ? <ReviewModule /> : <div className="info-strip">正在连接本地存储…</div>)}
            {activeModule === "monitor" && <MonitorModule />}
            {activeModule === "overview" && <OverviewModule />}
            {activeModule === "screening" && <ScreeningModule />}
            {activeModule === "stock" && <StockModule />}
            {activeModule === "ai_ops" && <AiOpsModule />}

            <footer>Agu 是研究与分析工具，不执行自动交易。数据源许可、历史规则完整性和市场覆盖率须在生产使用前单独验收。</footer>
          </div>
        </div>
      </main>
    </WorkbenchContext.Provider>
  );
}
