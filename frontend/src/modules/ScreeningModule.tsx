import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteJson,
  getJson,
  postJson,
  type LiveQuoteItem,
  type MarketScanResult,
  type TechnicalScreen,
  type WatchlistItem,
  type WatchlistTier,
} from "../api";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";
import { downloadCsv, formatNumber } from "../format";

const TIER_LABELS: Record<WatchlistTier, string> = {
  leader: "龙头核心",
  pullback: "回踩观察",
  holding: "当前持仓",
  blacklist: "排雷黑名单",
};

function parseOptionalNumber(raw: string, label: string): { value: number | null; error?: string } {
  const trimmed = raw.trim();
  if (!trimmed) return { value: null };
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    return { value: null, error: `「${label}」请输入合法数字（例如 10 或 -5.5），不要包含 % 等符号。` };
  }
  return { value: num };
}

export function ScreeningModule() {
  const { tradeDate, asofMode, indexId, resolveAsof, selectInstrument, refreshTick } = useWorkbench();
  const [technical, setTechnical] = useState<TechnicalScreen | null>(null);
  const [screenLoading, setScreenLoading] = useState(false);
  const [screenError, setScreenError] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const scanAbortRef = useRef<AbortController | null>(null);

  const [scanPreset, setScanPreset] = useState("");
  const [scanMinRet20, setScanMinRet20] = useState("");
  const [scanMaxRsi, setScanMaxRsi] = useState("");
  const [scanMinVolRatio, setScanMinVolRatio] = useState("");
  const [scanSortBy, setScanSortBy] = useState("score");
  const [scanExcludeSt, setScanExcludeSt] = useState(true);
  const [scanBusy, setScanBusy] = useState(false);
  const [scanResult, setScanResult] = useState<MarketScanResult | null>(null);
  const [scanError, setScanError] = useState("");

  const [watchlistTier, setWatchlistTier] = useState<WatchlistTier>("leader");
  const [watchlists, setWatchlists] = useState<WatchlistItem[]>([]);
  const [wlQuotes, setWlQuotes] = useState<Record<string, LiveQuoteItem>>({});
  const [wlInst, setWlInst] = useState("");
  const [wlNotes, setWlNotes] = useState("");
  const [wlMessage, setWlMessage] = useState("");

  const loadTechnicalScreen = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setScreenLoading(true);
    setScreenError("");
    const asof = resolveAsof();
    try {
      const result = await getJson<TechnicalScreen>(
        `/api/v1/market-data/screening/technical?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&limit=50&lookback_sessions=120${asofMode === "latest" ? "&allow_late_snapshot=true" : ""}`,
        controller.signal,
      );
      if (!controller.signal.aborted) setTechnical(result);
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      setScreenError(err instanceof Error ? err.message : "技术初筛请求失败。");
    } finally {
      if (!controller.signal.aborted) setScreenLoading(false);
    }
  }, [tradeDate, asofMode, resolveAsof]);

  const loadWatchlists = useCallback(async () => {
    try {
      const res = await getJson<{ count: number; items: WatchlistItem[] }>("/api/v1/workbench/watchlists");
      setWatchlists(res.items);
      const ids = Array.from(new Set(res.items.map((w) => w.instrument_id)));
      if (ids.length > 0) {
        try {
          const qr = await getJson<{ items: LiveQuoteItem[] }>(
            `/api/v1/review/quotes?instruments=${encodeURIComponent(ids.join(","))}`,
          );
          const map: Record<string, LiveQuoteItem> = {};
          for (const q of qr.items) map[q.instrument_id] = q;
          setWlQuotes(map);
        } catch {
          // live quotes are optional enrichment
        }
      } else {
        setWlQuotes({});
      }
    } catch (err) {
      setWlMessage(err instanceof Error ? err.message : "自选池读取失败。");
    }
  }, []);

  useEffect(() => {
    void loadTechnicalScreen();
    void loadWatchlists();
    return () => {
      abortRef.current?.abort();
      scanAbortRef.current?.abort();
    };
  }, [loadTechnicalScreen, loadWatchlists, refreshTick]);

  // Clear stale scan result whenever global date / refresh changes.
  useEffect(() => {
    scanAbortRef.current?.abort();
    setScanResult(null);
    setScanError("");
  }, [tradeDate, refreshTick]);

  const runMarketScanner = async (overridePreset?: string) => {
    const activePreset = overridePreset !== undefined ? overridePreset : scanPreset;
    if (overridePreset !== undefined) setScanPreset(overridePreset);

    const minRet = parseOptionalNumber(scanMinRet20, "最小20日涨幅%");
    const maxRsi = parseOptionalNumber(scanMaxRsi, "最大 RSI(14)");
    const minVol = parseOptionalNumber(scanMinVolRatio, "最小20日量比");
    const inputErr = minRet.error ?? maxRsi.error ?? minVol.error;
    if (inputErr) {
      setScanError(inputErr);
      return;
    }

    scanAbortRef.current?.abort();
    const controller = new AbortController();
    scanAbortRef.current = controller;
    setScanBusy(true);
    setScanError("");
    try {
      const result = await postJson<MarketScanResult>(
        "/api/v1/market-data/screening/scan",
        {
          trade_date: tradeDate,
          asof: resolveAsof(),
          benchmark_index_id: indexId || "000300.SH",
          preset: activePreset || null,
          min_return_20d_pct: minRet.value,
          max_rsi14: maxRsi.value,
          min_volume_ratio_20: minVol.value,
          exclude_st: scanExcludeSt,
          sort_by: scanSortBy,
          limit: 50,
        },
        controller.signal,
      );
      if (!controller.signal.aborted) setScanResult(result);
    } catch (error) {
      if ((error as Error)?.name === "AbortError") return;
      setScanResult(null);
      setScanError(error instanceof Error ? error.message : "全市场扫描失败。");
    } finally {
      if (!controller.signal.aborted) setScanBusy(false);
    }
  };

  const addToWatchlist = async (instrumentId: string, tier: WatchlistTier, notes?: string) => {
    const clean = instrumentId.trim().toUpperCase();
    if (!clean) return;
    setWlMessage("");
    try {
      await postJson<WatchlistItem>("/api/v1/workbench/watchlists", {
        tier,
        instrument_id: clean,
        notes: notes?.trim() || null,
      });
      setWlMessage(`已将 ${clean} 加入「${TIER_LABELS[tier]}」`);
      setWlInst("");
      setWlNotes("");
      await loadWatchlists();
    } catch (err) {
      setWlMessage(err instanceof Error ? err.message : "加入自选池失败。");
    }
  };

  const removeFromWatchlist = async (tier: WatchlistTier, instrumentId: string) => {
    try {
      await deleteJson(`/api/v1/workbench/watchlists/${encodeURIComponent(tier)}/${encodeURIComponent(instrumentId)}`);
      await loadWatchlists();
    } catch (err) {
      setWlMessage(err instanceof Error ? err.message : "移除自选池失败。");
    }
  };

  const visibleWatchlist = watchlists.filter((item) => item.tier === watchlistTier);

  return (
    <>
      {screenError && (
        <div className="error-strip" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <span>{screenError}</span>
          <button type="button" className="secondary-button" onClick={() => void loadTechnicalScreen()}>重试</button>
        </div>
      )}

      <Panel
        title="历史时点技术面候选初筛"
        hint={screenLoading ? "正在计算技术初筛…" : "事件时点证券池 · 规则评分 · 点击代码切至个股工作台"}
      >
        <div className="screen-summary">
          <span>时点证券池 {formatNumber(technical?.universe_instruments, 0)}</span>
          <span>行情观测 {formatNumber(technical?.observed_instruments, 0)}</span>
          <span>合格样本 {formatNumber(technical?.eligible_instruments, 0)}</span>
          <span>数据/历史排除 {formatNumber(technical?.excluded_instruments, 0)}</span>
          <span>分类覆盖 {technical?.universe_classification_coverage_pct == null ? "—" : `${formatNumber(technical?.universe_classification_coverage_pct)}%`}</span>
        </div>
        <div className="table-wrap">
          <table className="screen-table">
            <thead>
              <tr>
                <th>股票</th><th>评分</th><th>5日</th><th>20日</th>
                <th>RSI14</th><th>量比20</th><th>ATR14%</th><th>状态 / 操作</th>
              </tr>
            </thead>
            <tbody>
              {(technical?.items ?? []).map((item) => (
                <tr key={item.instrument_id}>
                  <td>
                    <button
                      type="button"
                      className="secondary-button"
                      style={{ padding: "2px 6px", marginRight: 6 }}
                      onClick={() => selectInstrument(item.instrument_id)}
                    >
                      {item.name}
                    </button>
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
                    <button
                      type="button"
                      className="secondary-button"
                      style={{ padding: "2px 6px", marginLeft: 6, fontSize: 11 }}
                      onClick={() => void addToWatchlist(item.instrument_id, watchlistTier, `${tradeDate} 技术初筛 ${item.score ?? ""}`)}
                    >
                      +{TIER_LABELS[watchlistTier]}
                    </button>
                    {item.risk_flags.length > 0 && <small className="risk-text">{item.risk_flags.join(", ")}</small>}
                    {item.reasons.length > 0 && <small className="reason-text" title={item.reasons.join(", ")}>{item.reasons.join(" · ")}</small>}
                  </td>
                </tr>
              ))}
              {!technical?.items.length && (
                <tr><td colSpan={8}>{screenLoading ? "正在加载…" : "暂无技术候选。请检查行情、上市日期、交易日历及数据截止时间。"}</td></tr>
              )}
            </tbody>
          </table>
        </div>
        {technical?.universe_data_warnings.length ? (
          <div className="subtle-note risk-text">
            证券池覆盖警告：{technical.universe_data_warnings.join(" · ")}
          </div>
        ) : null}
        <div className="subtle-note">
          {technical?.universe_basis ?? "技术筛选结果尚未加载。"}
        </div>
      </Panel>

      <Panel
        title="全市场多条件扫描选股器"
        hint={`基准 ${indexId || "000300.SH"} · 预设策略 + 自由组合过滤 · 可一键加入自选池`}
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
              disabled={scanBusy}
              className={scanPreset === key ? "active-chip" : ""}
              onClick={() => void runMarketScanner(key)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="sample-upload">
          <label>最小20日涨幅%
            <input inputMode="decimal" value={scanMinRet20} onChange={(e) => setScanMinRet20(e.target.value)} placeholder="可选，如 5" />
          </label>
          <label>最大 RSI(14)
            <input inputMode="decimal" value={scanMaxRsi} onChange={(e) => setScanMaxRsi(e.target.value)} placeholder="可选，如 35" />
          </label>
          <label>最小20日量比
            <input inputMode="decimal" value={scanMinVolRatio} onChange={(e) => setScanMinVolRatio(e.target.value)} placeholder="可选，如 1.5" />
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
                      <td style={{ display: "flex", gap: 6 }}>
                        <button type="button" className="secondary-button" onClick={() => selectInstrument(item.instrument_id)}>
                          看K线
                        </button>
                        <button type="button" className="secondary-button" onClick={() => void addToWatchlist(item.instrument_id, watchlistTier)}>
                          加入{TIER_LABELS[watchlistTier]}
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

      <Panel title="分层自选池（SQLite WAL）" hint="龙头核心 / 回踩观察 / 持仓 / 排雷黑名单 · 自动关联最新报价">
        <div className="quick-chips">
          {(Object.keys(TIER_LABELS) as WatchlistTier[]).map((tier) => (
            <button
              key={tier}
              type="button"
              className={watchlistTier === tier ? "active-chip" : ""}
              onClick={() => setWatchlistTier(tier)}
            >
              {TIER_LABELS[tier]}（{watchlists.filter((w) => w.tier === tier).length}）
            </button>
          ))}
        </div>
        <div className="sample-upload">
          <label>证券代码
            <input value={wlInst} onChange={(e) => setWlInst(e.target.value.toUpperCase())} placeholder="如 600519.SH" />
          </label>
          <label>备注
            <input value={wlNotes} onChange={(e) => setWlNotes(e.target.value)} placeholder="观察逻辑 / 排雷原因" />
          </label>
          <button type="button" onClick={() => void addToWatchlist(wlInst, watchlistTier, wlNotes)}>
            加入「{TIER_LABELS[watchlistTier]}」
          </button>
        </div>
        {wlMessage && <div className="subtle-note">{wlMessage}</div>}
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>代码 / 名称</th><th>最新价</th><th>涨跌幅</th><th>分层</th><th>备注</th><th>更新时间</th><th>操作</th></tr>
            </thead>
            <tbody>
              {visibleWatchlist.map((w) => {
                const q = wlQuotes[w.instrument_id];
                return (
                  <tr key={w.item_id}>
                    <td>
                      <button type="button" className="secondary-button" onClick={() => selectInstrument(w.instrument_id)}>
                        {q ? `${q.name} (${w.instrument_id})` : w.instrument_id}
                      </button>
                    </td>
                    <td>{q ? q.price.toFixed(2) : "—"}</td>
                    <td style={{ color: q ? (q.pct_change >= 0 ? "#f08c8c" : "#72d5a2") : undefined }}>
                      {q ? `${q.pct_change >= 0 ? "+" : ""}${q.pct_change}%` : "—"}
                    </td>
                    <td>{TIER_LABELS[w.tier]}</td>
                    <td>{w.notes ?? "—"}</td>
                    <td>{w.updated_at.slice(0, 19).replace("T", " ")}</td>
                    <td>
                      <button type="button" className="secondary-button" onClick={() => void removeFromWatchlist(w.tier, w.instrument_id)}>
                        移除
                      </button>
                    </td>
                  </tr>
                );
              })}
              {visibleWatchlist.length === 0 && (
                <tr><td colSpan={7}>当前分层暂无标的。</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Panel>
    </>
  );
}
