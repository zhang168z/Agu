import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { EChartsOption } from "echarts";
import { getJson, type LiveQuoteItem, type WatchlistItem, type WatchlistTier } from "../api";
import { EChart } from "../components/EChart";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";

interface EvaluatedCondition {
  kind: string;
  label: string;
  met: boolean;
}

interface LiveTheme {
  sector_id: string;
  sector_name: string;
  live_rank: number;
  pct_change: number;
  turnover_yi: number | null;
  leader_id: string | null;
  leader_name: string;
  leader_pct: number | null;
  prior_top5_days: number;
  was_mainline: boolean;
  ma_status?: string | null;
  ret_20d?: number | null;
  vol_ratio?: number | null;
  verdict: string;
  reason: string;
}

interface MonitorItem {
  instrument_id: string;
  name: string;
  role: string;
  mainline: string | null;
  prev_close: number;
  stop_price: number | null;
  entry_summary: string;
  live: {
    price: number;
    open_pct: number | null;
    pct_change: number;
    turnover_yi: number | null;
    quote_time: string;
  } | null;
  evaluated_conditions: EvaluatedCondition[];
  entry_triggered: boolean;
  stop_hit: boolean;
}

interface MonitorPayload {
  base_trade_date: string;
  checked_at: string;
  is_trading_session: boolean;
  is_stale_quote?: boolean;
  latest_quote_date?: string | null;
  quote_error?: string | null;
  theme_error?: string | null;
  live_themes: LiveTheme[];
  items: MonitorItem[];
}

interface IntradayPoint {
  time: string;
  price: number;
  vwap: number;
  volume_lots: number;
  pct_change: number | null;
}

interface IntradayPayload {
  instrument_id: string;
  name: string;
  trade_date: string;
  prev_close: number | null;
  points: IntradayPoint[];
}

const TIER_LABELS: Record<WatchlistTier, string> = {
  leader: "龙头核心",
  pullback: "回踩观察",
  holding: "当前持仓",
  blacklist: "排雷黑名单",
};

function verdictClass(verdict: string): string {
  if (verdict === "主线延续") return "badge-mainline";
  if (verdict === "趋势加速" || verdict === "二次发酵") return "badge-core";
  if (verdict === "新题材首启" || verdict === "主线分歧") return "badge-dragon";
  if (verdict.includes("一日游")) return "badge-warn";
  return "badge-muted";
}

export function MonitorModule() {
  const { selectInstrument } = useWorkbench();
  const [data, setData] = useState<MonitorPayload | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [watchlistItems, setWatchlistItems] = useState<WatchlistItem[]>([]);
  const [watchlistQuotes, setWatchlistQuotes] = useState<Record<string, LiveQuoteItem>>({});
  const [watchlistError, setWatchlistError] = useState("");

  const [chartSymbol, setChartSymbol] = useState("");
  const [chartInput, setChartInput] = useState("");
  const [intraday, setIntraday] = useState<IntradayPayload | null>(null);
  const [intradayBusy, setIntradayBusy] = useState(false);
  const [intradayError, setIntradayError] = useState("");

  const isTradingRef = useRef(false);
  const chartSymbolRef = useRef("");
  const monitorAbortRef = useRef<AbortController | null>(null);
  const intradayAbortRef = useRef<AbortController | null>(null);
  const wlAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    chartSymbolRef.current = chartSymbol;
  }, [chartSymbol]);

  const loadIntraday = useCallback(async (symbol: string) => {
    const clean = symbol.trim().toUpperCase();
    if (!clean) return;
    intradayAbortRef.current?.abort();
    const controller = new AbortController();
    intradayAbortRef.current = controller;
    setIntradayBusy(true);
    setIntradayError("");
    try {
      const res = await getJson<IntradayPayload>(
        `/api/v1/review/intraday/${encodeURIComponent(clean)}`,
        controller.signal,
      );
      if (!controller.signal.aborted) setIntraday(res);
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      if (!controller.signal.aborted) {
        setIntraday(null);
        setIntradayError(err instanceof Error ? err.message : "加载分时走势失败");
      }
    } finally {
      if (!controller.signal.aborted) setIntradayBusy(false);
    }
  }, []);

  const loadWatchlistQuotes = useCallback(async () => {
    wlAbortRef.current?.abort();
    const controller = new AbortController();
    wlAbortRef.current = controller;
    try {
      const res = await getJson<{ count: number; items: WatchlistItem[] }>(
        "/api/v1/workbench/watchlists",
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setWatchlistItems(res.items);
      const ids = Array.from(new Set(res.items.map((w) => w.instrument_id)));
      if (ids.length === 0) {
        setWatchlistQuotes({});
        setWatchlistError("");
        return;
      }
      const quoteRes = await getJson<{ items: LiveQuoteItem[] }>(
        `/api/v1/review/quotes?instruments=${encodeURIComponent(ids.join(","))}`,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      const map: Record<string, LiveQuoteItem> = {};
      for (const q of quoteRes.items) map[q.instrument_id] = q;
      setWatchlistQuotes(map);
      setWatchlistError("");
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      setWatchlistError(err instanceof Error ? err.message : "自选池行情读取失败");
    }
  }, []);

  const load = useCallback(async () => {
    monitorAbortRef.current?.abort();
    const controller = new AbortController();
    monitorAbortRef.current = controller;
    setBusy(true);
    try {
      const res = await getJson<MonitorPayload>("/api/v1/review/monitor", controller.signal);
      if (controller.signal.aborted) return;
      isTradingRef.current = res.is_trading_session;
      setData(res);
      setError("");
      setChartSymbol((prev) => {
        if (prev) return prev;
        const first = res.items[0]?.instrument_id ?? res.live_themes[0]?.leader_id ?? "";
        if (first) setChartInput(first);
        return first;
      });
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      setError(err instanceof Error ? err.message : "刷新盯盘行情失败");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }, []);

  // Mount + single stable 60s timer reading latest refs (never re-created on symbol change).
  useEffect(() => {
    void load();
    void loadWatchlistQuotes();
    const id = window.setInterval(() => {
      if (!isTradingRef.current) return;
      void load();
      void loadWatchlistQuotes();
      if (chartSymbolRef.current) void loadIntraday(chartSymbolRef.current);
    }, 60_000);
    return () => {
      window.clearInterval(id);
      monitorAbortRef.current?.abort();
      intradayAbortRef.current?.abort();
      wlAbortRef.current?.abort();
    };
  }, [load, loadIntraday, loadWatchlistQuotes]);

  useEffect(() => {
    if (chartSymbol) void loadIntraday(chartSymbol);
  }, [chartSymbol, loadIntraday]);

  const pickChart = (symbol: string) => {
    const clean = symbol.trim().toUpperCase();
    if (!clean) return;
    setChartInput(clean);
    setChartSymbol(clean);
  };

  const handleChartSubmit = (e: FormEvent) => {
    e.preventDefault();
    pickChart(chartInput);
  };

  const chartOption = useMemo<EChartsOption>(() => {
    if (!intraday || intraday.points.length === 0) return {};
    const times = intraday.points.map((p) => p.time);
    const prices = intraday.points.map((p) => p.price);
    const vwaps = intraday.points.map((p) => p.vwap);
    const vols = intraday.points.map((p) => p.volume_lots);
    const prev = intraday.prev_close;
    return {
      animation: false,
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      legend: { top: 0, textStyle: { color: "#9aa8b8", fontSize: 11 }, data: ["分时价", "均价线", "成交量(手)"] },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: [
        { left: 60, right: 20, top: 32, height: "54%" },
        { left: 60, right: 20, top: "74%", height: "18%" },
      ],
      xAxis: [
        { type: "category", data: times, boundaryGap: false, axisLabel: { show: false }, axisLine: { lineStyle: { color: "#344354" } } },
        { type: "category", gridIndex: 1, data: times, boundaryGap: false, axisLabel: { color: "#9aa8b8" }, axisLine: { lineStyle: { color: "#344354" } } },
      ],
      yAxis: [
        {
          type: "value",
          scale: true,
          axisLabel: { color: "#9aa8b8" },
          splitLine: { lineStyle: { color: "#263544" } },
        },
        {
          type: "value",
          gridIndex: 1,
          splitNumber: 2,
          axisLabel: { show: false },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: "分时价",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 2, color: "#5ec2f6" },
          data: prices,
          markLine: prev
            ? {
                symbol: "none",
                silent: true,
                lineStyle: { type: "dashed", color: "#94a3b8" },
                label: { formatter: `昨收 ${prev.toFixed(2)}`, color: "#cbd5e1" },
                data: [{ yAxis: prev }],
              }
            : undefined,
        },
        {
          name: "均价线",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.5, color: "#f6c95e" },
          data: vwaps,
        },
        {
          name: "成交量(手)",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 1,
          itemStyle: { color: "rgba(148,163,184,0.5)" },
          data: vols,
        },
      ],
    };
  }, [intraday]);

  const lastPt = intraday?.points[intraday.points.length - 1] ?? null;

  return (
    <div className="review-stack">
      <Panel
        title="当日盘中主线与一日游判断"
        hint={
          data
            ? `结合新浪实时概念榜与基准复盘日（${data.base_trade_date}）近 5 日主线记录对比`
            : "正在加载实时概念排行…"
        }
      >
        <div className="monitor-toolbar">
          <button type="button" onClick={() => { void load(); void loadWatchlistQuotes(); }} disabled={busy}>
            {busy ? "刷新中…" : "立即刷新"}
          </button>
          {data && (
            <span className="monitor-legend">
              <span>{data.is_trading_session ? "交易中（每 60 秒自动刷新）" : "休市（已停止自动轮询）"} · 更新 {data.checked_at.slice(11, 19)}</span>
            </span>
          )}
        </div>
        {data?.is_stale_quote && (
          <div className="warning-strip">
            <strong>非新交易日实时行情</strong>
            <span>
              当前为休市或行情日期（{data.latest_quote_date ?? "未知"}）不晚于基准复盘日（{data.base_trade_date}），已禁用进场/止损闪烁提示，仅供静态参考。
            </span>
          </div>
        )}
        {data?.quote_error && <div className="warning-strip"><strong>行情告警</strong><span>{data.quote_error}</span></div>}
        {data?.theme_error && <div className="warning-strip"><strong>概念告警</strong><span>{data.theme_error}</span></div>}
        {error && (
          <div className="warning-strip" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
            <div><strong>盯盘异常</strong><span style={{ marginLeft: 8 }}>{error}</span></div>
            <button type="button" className="secondary-button" onClick={() => void load()}>重试</button>
          </div>
        )}
        {data && data.live_themes.length === 0 && !data.theme_error && <p>暂未获取到实时概念排行。</p>}
        {data && data.live_themes.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>排名</th>
                <th>概念板块</th>
                <th>实时涨幅</th>
                <th>成交(亿)</th>
                <th>领涨股</th>
                <th>均线 / 20日走势</th>
                <th>预计量比</th>
                <th>近5日前5</th>
                <th>判定</th>
                <th>判断理由</th>
              </tr>
            </thead>
            <tbody>
              {data.live_themes.map((t) => (
                <tr key={t.sector_id}>
                  <td>#{t.live_rank}</td>
                  <td><strong>{t.sector_name}</strong></td>
                  <td>{t.pct_change >= 0 ? `+${t.pct_change}%` : `${t.pct_change}%`}</td>
                  <td>{t.turnover_yi ?? "—"}</td>
                  <td>
                    {t.leader_id ? (
                      <button type="button" className="link-btn" onClick={() => pickChart(t.leader_id!)}>
                        {t.leader_name} {t.leader_pct != null ? `(${t.leader_pct >= 0 ? "+" : ""}${t.leader_pct}%)` : ""}
                      </button>
                    ) : (
                      t.leader_name || "—"
                    )}
                  </td>
                  <td>{t.ma_status ? `${t.ma_status}${t.ret_20d != null ? ` (${t.ret_20d >= 0 ? "+" : ""}${t.ret_20d}%)` : ""}` : "—"}</td>
                  <td>{t.vol_ratio != null ? t.vol_ratio.toFixed(2) : "—"}</td>
                  <td>{t.prior_top5_days} 日</td>
                  <td><span className={verdictClass(t.verdict)}>{t.verdict}</span></td>
                  <td>{t.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel
        title={`分时走势${intraday ? ` · ${intraday.name} (${intraday.instrument_id})` : ""}`}
        hint={
          lastPt
            ? `交易日 ${intraday?.trade_date} · 现价 ${lastPt.price.toFixed(2)}（${lastPt.pct_change != null ? `${lastPt.pct_change >= 0 ? "+" : ""}${lastPt.pct_change}%` : "—"}）· 均价 ${lastPt.vwap.toFixed(2)}`
            : "点击下方领涨股或关注标的查看分时，也可手动输入代码"
        }
      >
        <form className="monitor-toolbar" onSubmit={handleChartSubmit}>
          <input
            value={chartInput}
            onChange={(e) => setChartInput(e.target.value.toUpperCase())}
            placeholder="例如 002212.SZ"
          />
          <button type="submit" disabled={intradayBusy}>{intradayBusy ? "加载中…" : "查看分时"}</button>
          {chartSymbol && (
            <button type="button" className="secondary-button" onClick={() => selectInstrument(chartSymbol)}>
              打开个股工作台
            </button>
          )}
        </form>
        {intradayError && <div className="warning-strip"><strong>分时异常</strong><span>{intradayError}</span></div>}
        {intraday && intraday.points.length > 0 ? (
          <EChart option={chartOption} style={{ height: 320 }} notMerge />
        ) : (
          !intradayError && <p>{intradayBusy ? "正在加载分时数据…" : "暂无分时数据。"}</p>
        )}
      </Panel>

      <Panel
        title="我的分层自选池实时监控"
        hint="读取 SQLite 自选池，可在「每日复盘 / 选股 / 个股工作台」一键添加"
      >
        {watchlistError && <div className="warning-strip"><strong>自选池行情异常</strong><span>{watchlistError}</span></div>}
        {watchlistItems.length === 0 ? (
          <p>暂无自选池标的。</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>标的</th>
                <th>分层</th>
                <th>现价</th>
                <th>涨跌幅</th>
                <th>成交(亿)</th>
                <th>备注</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {watchlistItems.map((w) => {
                const q = watchlistQuotes[w.instrument_id];
                return (
                  <tr key={w.item_id}>
                    <td>
                      <button type="button" className="link-btn" onClick={() => pickChart(w.instrument_id)}>
                        {q ? `${q.name} (${w.instrument_id})` : w.instrument_id}
                      </button>
                    </td>
                    <td>{TIER_LABELS[w.tier]}</td>
                    <td>{q ? q.price.toFixed(2) : "—"}</td>
                    <td style={{ color: q ? (q.pct_change >= 0 ? "#f08c8c" : "#72d5a2") : undefined }}>
                      {q ? `${q.pct_change >= 0 ? "+" : ""}${q.pct_change}%` : "—"}
                    </td>
                    <td>{q?.turnover_yi ?? "—"}</td>
                    <td>{w.notes ?? "—"}</td>
                    <td>
                      <button type="button" className="secondary-button" onClick={() => pickChart(w.instrument_id)}>
                        看分时
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel
        title="复盘关注标的实时进场 / 止损监控"
        hint={
          data
            ? `基准复盘日 ${data.base_trade_date} · 点击「看分时」切换上方走势`
            : "正在加载明日重点关注标的…"
        }
      >
        <div className="monitor-toolbar">
          <span className="monitor-legend">
            <span className="legend-hit">黄色闪烁 = 命中进场条件（仅新交易日盘中有效）</span>
            <span className="legend-stop">红色 = 跌破止损</span>
          </span>
        </div>
        {data && data.items.length === 0 && <p>当前无重点关注标的。</p>}
        {data && data.items.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>标的</th>
                <th>角色</th>
                <th>现价</th>
                <th>涨跌幅</th>
                <th>开盘涨幅</th>
                <th>成交(亿)</th>
                <th>进场 / 止损条件实时检查</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => {
                const rowClass = !data.is_stale_quote
                  ? item.stop_hit
                    ? "monitor-row-stop"
                    : item.entry_triggered
                      ? "monitor-row-hit"
                      : ""
                  : "";
                return (
                  <tr key={item.instrument_id} className={rowClass}>
                    <td>
                      <button type="button" className="link-btn" onClick={() => pickChart(item.instrument_id)}>
                        {item.name} ({item.instrument_id})
                      </button>
                    </td>
                    <td>{item.role}</td>
                    <td>{item.live ? item.live.price.toFixed(2) : "—"}</td>
                    <td>{item.live ? `${item.live.pct_change >= 0 ? "+" : ""}${item.live.pct_change}%` : "—"}</td>
                    <td>{item.live?.open_pct != null ? `${item.live.open_pct >= 0 ? "+" : ""}${item.live.open_pct}%` : "—"}</td>
                    <td>{item.live?.turnover_yi ?? "—"}</td>
                    <td>
                      <ul className="cond-list">
                        {item.evaluated_conditions.map((c) => (
                          <li key={c.label} className={c.met ? (c.kind === "stop_below" ? "cond-stop" : "cond-met") : ""}>
                            {c.met ? "✓ " : "○ "}{c.label}
                          </li>
                        ))}
                      </ul>
                    </td>
                    <td>
                      <button type="button" className="secondary-button" onClick={() => pickChart(item.instrument_id)}>
                        看分时
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Panel>
    </div>
  );
}
