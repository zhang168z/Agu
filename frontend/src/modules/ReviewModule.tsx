import { useCallback, useEffect, useState } from "react";
import { getJson, postJson, type WatchlistItem as StoredWatchlistItem, type WatchlistTier } from "../api";
import { Metric } from "../components/Metric";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";

interface ThemeItem {
  sector_id: string;
  sector_name: string;
  score: number;
  zt_count: number;
  pct_change: number;
  turnover_share_pct: number;
  top5_days_5d: number;
  is_mainline: boolean;
  reasons: string[];
}

interface LadderStock {
  instrument_id: string;
  name: string;
  streak: number;
  pct_change: number | null;
  one_word: boolean;
  mainlines: string[];
  is_space_dragon: boolean;
  first_seal_time?: string | null;
  open_count?: number | null;
  seal_amount_wan?: number | null;
}

interface RoleStock {
  instrument_id: string;
  name: string;
  role: string;
  mainline?: string | null;
  mainlines?: string[];
  streak?: number | null;
  close: number;
  pct_change: number | null;
  float_mv?: number | null;
  turnover_yi?: number;
  reasons: string[];
}

interface WarningItem {
  instrument_id: string;
  name: string;
  tag: string;
  mainline: string | null;
  pct_change: number | null;
  ret_5d: number | null;
  reason: string;
}

interface ReviewWatchlistItem {
  instrument_id: string;
  name: string;
  role: string;
  mainline: string | null;
  prev_close: number;
  streak: number | null;
  ma5: number | null;
  ma10: number | null;
  stop_price: number | null;
  entry_summary: string;
  reasons: string[];
}

interface DailyReviewPayload {
  trade_date: string;
  coverage: { covered_instruments: number; total_active_instruments: number; coverage_pct: number };
  data_freshness?: { last_sync_at: string | null; is_intraday_partial: boolean };
  emotion: {
    phase: string;
    summary: string;
    zt_count: number;
    zb_count: number;
    dt_count: number;
    zb_rate_pct: number | null;
    up_ratio_pct: number | null;
    max_board: number;
    promotion_1to2_pct: number | null;
  };
  themes: ThemeItem[];
  mainlines: ThemeItem[];
  ladder: { board: number; stocks: LadderStock[] }[];
  dragons: RoleStock[];
  core_stocks: RoleStock[];
  front_runners: RoleStock[];
  warnings: WarningItem[];
  watchlist: ReviewWatchlistItem[];
  data_notes: string[];
}

interface FastSyncResponse {
  trade_date: string;
  bars_saved: number;
  indices_saved: number;
  limit_pool_saved: number;
  limit_pool_error?: string | null;
  elapsed_seconds: number;
  is_intraday_partial: boolean;
}

export function ReviewModule() {
  const { tradeDate, setTradeDate, refreshTick, refreshSummary, selectInstrument } = useWorkbench();
  const [data, setData] = useState<DailyReviewPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncNotice, setSyncNotice] = useState("");
  const [syncIsWarning, setSyncIsWarning] = useState(false);
  const [localTick, setLocalTick] = useState(0);
  const [wlNotice, setWlNotice] = useState("");

  const addToWatchlist = useCallback(async (instrumentId: string, tier: WatchlistTier, note: string) => {
    setWlNotice("");
    try {
      await postJson<StoredWatchlistItem>("/api/v1/workbench/watchlists", {
        tier,
        instrument_id: instrumentId.toUpperCase(),
        notes: note,
      });
      setWlNotice(`已将 ${instrumentId} 加入自选池（${tier === "leader" ? "龙头核心" : "回踩观察"}）`);
    } catch (err) {
      setWlNotice(`加入自选失败：${err instanceof Error ? err.message : "请求异常"}`);
    }
  }, []);

  const runFastSync = useCallback(async () => {
    setSyncBusy(true);
    setSyncIsWarning(false);
    setSyncNotice("正在拉取全市场收盘数据与涨停池（约 15 秒）…");
    try {
      const res = await postJson<FastSyncResponse>("/api/v1/review/sync", {}, undefined, 120_000);
      if (res.bars_saved === 0) {
        setSyncIsWarning(true);
        setSyncNotice("同步完成但未写入任何日线，请先导入股票主表（Sync-ReviewData.ps1 -Backfill）。");
      } else {
        const poolText = res.limit_pool_error
          ? `涨停池拉取失败（${res.limit_pool_error}）`
          : `涨停/炸板/跌停池 ${res.limit_pool_saved} 条`;
        setSyncIsWarning(Boolean(res.limit_pool_error));
        setSyncNotice(
          `同步完成（${res.elapsed_seconds}s）：${res.trade_date} 日线 ${res.bars_saved} 只、${poolText}${res.is_intraday_partial ? "（当前仍在盘中）" : "（已收盘）"}。`,
        );
        if (res.trade_date && res.trade_date !== tradeDate) {
          setTradeDate(res.trade_date);
        }
      }
      void refreshSummary();
      setLocalTick((t) => t + 1);
    } catch (err) {
      setSyncIsWarning(true);
      setSyncNotice(`同步失败：${err instanceof Error ? err.message : "请求异常"}`);
    } finally {
      setSyncBusy(false);
    }
  }, [refreshSummary, setTradeDate, tradeDate]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    void (async () => {
      try {
        const res = await getJson<DailyReviewPayload>(
          `/api/v1/review/daily?trade_date=${encodeURIComponent(tradeDate)}`,
          controller.signal,
        );
        if (!controller.signal.aborted) setData(res);
      } catch (err) {
        if ((err as Error)?.name === "AbortError") return;
        setData(null);
        setError(err instanceof Error ? err.message : "加载每日复盘失败");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [tradeDate, refreshTick, localTick]);

  const syncBar = (
    <div className={data?.data_freshness?.is_intraday_partial || syncIsWarning ? "warning-strip" : "info-strip"}>
      <strong>
        {data?.data_freshness?.is_intraday_partial ? "⚠️ 盘中未收盘快照" : "数据状态"}
      </strong>
      <span>
        {data?.data_freshness?.last_sync_at
          ? `更新于 ${data.data_freshness.last_sync_at.slice(0, 19).replace("T", " ")}`
          : "点击右侧按钮可拉取最新收盘行情"}
        {data?.data_freshness?.is_intraday_partial ? "（收盘后请点击右侧按钮覆盖为收盘价）" : ""}
        {syncNotice ? ` · ${syncNotice}` : ""}
      </span>
      <button type="button" onClick={() => void runFastSync()} disabled={syncBusy}>
        {syncBusy ? "同步中…" : "盘后一键同步（约15秒）"}
      </button>
    </div>
  );

  if (loading) return <div className="review-stack">{syncBar}<div className="info-strip">正在生成 {tradeDate} 复盘报告…</div></div>;
  if (error) {
    return (
      <div className="review-stack">
        {syncBar}
        <div className="warning-strip" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
          <div>
            <strong>无法生成复盘</strong>
            <span style={{ marginLeft: 8 }}>{error}</span>
          </div>
          <button type="button" className="secondary-button" onClick={() => setLocalTick((t) => t + 1)}>
            重试
          </button>
        </div>
      </div>
    );
  }
  if (!data) return syncBar;

  const em = data.emotion;
  return (
    <div className="review-stack">
      {syncBar}
      {wlNotice && <div className="info-strip">{wlNotice}</div>}

      <Panel
        title={`情绪温度计 · ${em.phase}`}
        hint={`${data.trade_date} · 覆盖 ${data.coverage.covered_instruments}/${data.coverage.total_active_instruments} 只（${data.coverage.coverage_pct}%）`}
      >
        <p className="review-summary-line">{em.summary}</p>
        <div className="metric-grid">
          <Metric label="涨停家数" value={String(em.zt_count)} />
          <Metric label="跌停家数" value={String(em.dt_count)} />
          <Metric label="炸板率" value={em.zb_rate_pct == null ? "—" : `${em.zb_rate_pct}%`} />
          <Metric label="1进2晋级率" value={em.promotion_1to2_pct == null ? "—" : `${em.promotion_1to2_pct}%`} />
          <Metric label="最高连板" value={`${em.max_board} 板`} />
          <Metric label="上涨家数占比" value={em.up_ratio_pct == null ? "—" : `${em.up_ratio_pct}%`} />
        </div>
      </Panel>

      <Panel title="主线题材排行" hint="近 5 日有 ≥2 日排名前 5 认定为主线（涨停 40% + 涨幅 30% + 成交占比 30%）">
        {data.themes.length === 0 ? (
          <p>暂无概念板块数据。</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>板块</th>
                <th>状态</th>
                <th>评分</th>
                <th>涨停</th>
                <th>涨幅</th>
                <th>成交占比</th>
                <th>判断理由</th>
              </tr>
            </thead>
            <tbody>
              {data.themes.map((t) => (
                <tr key={t.sector_id}>
                  <td><strong>{t.sector_name}</strong></td>
                  <td>{t.is_mainline ? <span className="badge-mainline">主线</span> : "轮动/非主线"}</td>
                  <td>{t.score}</td>
                  <td>{t.zt_count}</td>
                  <td>{t.pct_change >= 0 ? `+${t.pct_change}%` : `${t.pct_change}%`}</td>
                  <td>{t.turnover_share_pct}%</td>
                  <td>{t.reasons.join(" · ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title="连板梯队" hint="金色标出全市场最高板（空间龙）">
        {data.ladder.length === 0 ? (
          <p>当日无涨停股。</p>
        ) : (
          <div className="ladder-grid">
            {data.ladder.map((col) => (
              <div key={col.board} className="ladder-col">
                <div className="ladder-head">{col.board} 连板（{col.stocks.length}）</div>
                {col.stocks.map((st) => (
                  <button
                    key={st.instrument_id}
                    type="button"
                    className={`ladder-card ${st.is_space_dragon ? "is-dragon" : ""}`}
                    onClick={() => selectInstrument(st.instrument_id)}
                  >
                    <strong>{st.name}</strong> <small>{st.instrument_id}</small>
                    <div className="ladder-meta">
                      {st.is_space_dragon && <span className="badge-dragon">空间龙</span>}
                      {st.one_word && <span>一字</span>}
                      {st.first_seal_time && <span>首封 {st.first_seal_time}</span>}
                      {st.open_count != null && <span>炸 {st.open_count} 次</span>}
                    </div>
                    {st.mainlines.length > 0 && <div className="ladder-theme">{st.mainlines.join(" / ")}</div>}
                  </button>
                ))}
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel title="容量中军" hint="主线内市值 ≥200 亿、成交额前 3、收盘站上 5/10 日线">
        {data.core_stocks.length === 0 ? (
          <p>当前主线暂无符合标准的容量中军。</p>
        ) : (
          <div className="role-grid">
            {data.core_stocks.map((c) => (
              <div key={c.instrument_id} className="role-card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <button type="button" className="link-btn" onClick={() => selectInstrument(c.instrument_id)}>
                    <strong>{c.name}</strong> <small>{c.instrument_id}</small>
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    style={{ padding: "2px 8px", fontSize: 11 }}
                    onClick={() => void addToWatchlist(c.instrument_id, "pullback", `${data.trade_date} 主线「${c.mainline ?? ""}」容量中军`)}
                  >
                    +自选
                  </button>
                </div>
                <div className="role-nums">
                  {c.mainline && <span className="badge-core" style={{ marginLeft: 0, marginRight: 6 }}>{c.mainline}</span>}
                  收盘 {c.close} · {c.pct_change != null ? `${c.pct_change >= 0 ? "+" : ""}${c.pct_change}%` : "—"} · 成交 {c.turnover_yi} 亿
                </div>
                <ul>{c.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel title="⚠️ 低位跟风 / 非主线提醒" hint="新手最容易买完不涨反跌的标的，供避坑参考">
        {data.warnings.length === 0 ? (
          <p>当日无显著跟风提醒。</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>标的</th>
                <th>标签</th>
                <th>今日涨幅</th>
                <th>5日涨幅</th>
                <th>为什么不建议追</th>
              </tr>
            </thead>
            <tbody>
              {data.warnings.map((w) => (
                <tr key={`${w.instrument_id}-${w.tag}`}>
                  <td>
                    <button type="button" className="link-btn" onClick={() => selectInstrument(w.instrument_id)}>
                      {w.name} ({w.instrument_id})
                    </button>
                  </td>
                  <td><span className="badge-warn">{w.tag}</span></td>
                  <td>{w.pct_change == null ? "—" : `${w.pct_change >= 0 ? "+" : ""}${w.pct_change}%`}</td>
                  <td>{w.ret_5d == null ? "—" : `${w.ret_5d >= 0 ? "+" : ""}${w.ret_5d}%`}</td>
                  <td>{w.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title="下个交易日重点关注与进场条件" hint="最多 10 只：空间龙、容量中军、前排连板">
        {data.watchlist.length === 0 ? (
          <p>暂无符合条件的明日关注标的。</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>标的</th>
                <th>角色</th>
                <th>主线</th>
                <th>昨收</th>
                <th>进场条件清单</th>
                <th>止损位</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {data.watchlist.map((w) => (
                <tr key={w.instrument_id}>
                  <td>
                    <button type="button" className="link-btn" onClick={() => selectInstrument(w.instrument_id)}>
                      {w.name} ({w.instrument_id})
                    </button>
                  </td>
                  <td>{w.role}{w.streak && w.streak >= 2 ? ` · ${w.streak}板` : ""}</td>
                  <td>{w.mainline || "—"}</td>
                  <td>{w.prev_close}</td>
                  <td>{w.entry_summary}</td>
                  <td><strong>{w.stop_price ?? "—"}</strong></td>
                  <td>
                    <button
                      type="button"
                      className="secondary-button"
                      style={{ padding: "2px 8px", fontSize: 11 }}
                      onClick={() => void addToWatchlist(w.instrument_id, w.role === "容量中军" ? "pullback" : "leader", `${data.trade_date} ${w.role} · ${w.entry_summary}`)}
                    >
                      +自选
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title="新手名词解释">
        <div className="glossary-grid">
          <div><strong>空间龙</strong><p>全市场连板高度最高的股票，决定题材情绪的天花板。</p></div>
          <div><strong>容量中军</strong><p>主线里大市值、成交额靠前、趋势稳健的核心股，适合低吸。</p></div>
          <div><strong>低位跟风</strong><p>同属主线但涨幅明显落后、没封板的小弟股，容易补跌。</p></div>
          <div><strong>弱转强</strong><p>昨天分歧或炸板、今天高开并快速翻红站稳昨收，说明资金承接强。</p></div>
        </div>
        {data.data_notes.length > 0 && (
          <p className="review-notes">口径说明：{data.data_notes.join(" ")}</p>
        )}
      </Panel>
    </div>
  );
}
