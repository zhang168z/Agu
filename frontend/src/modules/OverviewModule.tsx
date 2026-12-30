import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  getJson,
  postJson,
  type DailyReview,
  type DailyReviewSnapshotItem,
  type IndicesOverview,
  type LimitLadder,
  type MarketActivity,
  type MarketBreadth,
  type MarketLimits,
  type MarketRegime,
  type SectorRotationItem,
  type SentimentTrend,
  type TurnoverExpansion,
} from "../api";
import { EChart } from "../components/EChart";
import { Metric } from "../components/Metric";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";
import { formatMoney, formatNumber } from "../format";

interface OverviewData {
  breadth: MarketBreadth | null;
  activity: MarketActivity | null;
  expansion: TurnoverExpansion | null;
  limits: MarketLimits | null;
  ladder: LimitLadder | null;
  regime: MarketRegime | null;
  indicesOverview: IndicesOverview | null;
  sentimentTrend: SentimentTrend | null;
  reviewWarnings: string[];
}

const emptyOverview: OverviewData = {
  breadth: null,
  activity: null,
  expansion: null,
  limits: null,
  ladder: null,
  regime: null,
  indicesOverview: null,
  sentimentTrend: null,
  reviewWarnings: [],
};

const REGIME_LABELS: Record<string, string> = {
  hot: "过热",
  strong: "偏强",
  neutral: "震荡中性",
  weak: "偏弱",
  risk_off: "退潮/避险",
  insufficient_data: "数据不足",
};

const TREND_LABELS: Record<string, string> = {
  above_moving_averages: "均线上方多头",
  below_moving_averages: "均线下方空头",
  mixed: "震荡分歧",
  no_data: "无数据",
  insufficient_history: "历史不足",
};

const STYLE_LABELS: Record<string, string> = {
  growth_led: "成长占优",
  large_cap_led: "大盘占优",
  balanced: "风格均衡",
  unavailable: "暂无数据",
};

const STAGE_LABELS: Record<string, string> = {
  leading: "领涨",
  improving: "改善",
  weakening: "转弱",
  lagging: "落后",
  insufficient_history: "历史不足",
};

const SECTOR_SORT_META: Record<string, { label: string; isPct: boolean }> = {
  return_5d_pct: { label: "5日涨幅", isPct: true },
  return_1d_pct: { label: "1日涨幅", isPct: true },
  return_20d_pct: { label: "20日涨幅", isPct: true },
  rs_5d_pct: { label: "5日超额RS", isPct: true },
  rank_change: { label: "排名跃升", isPct: false },
};

export function OverviewModule() {
  const { tradeDate, indexId, resolveAsof, summary, refreshTick } = useWorkbench();
  const [sectorSortBy, setSectorSortBy] = useState("return_5d_pct");
  const [data, setData] = useState<OverviewData>(emptyOverview);
  const [sectors, setSectors] = useState<SectorRotationItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [sectorLoading, setSectorLoading] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [snapshotBusy, setSnapshotBusy] = useState(false);
  const [snapshotMessage, setSnapshotMessage] = useState("");
  const [snapshots, setSnapshots] = useState<DailyReviewSnapshotItem[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const sectorAbortRef = useRef<AbortController | null>(null);

  const loadSnapshots = useCallback(async () => {
    try {
      const res = await getJson<{ items: DailyReviewSnapshotItem[] }>(
        "/api/v1/market-data/daily-review/snapshots?limit=10",
      );
      setSnapshots(res.items);
    } catch {
      // ignore if table/storage not ready
    }
  }, []);

  const loadOverview = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const { signal } = controller;
    const asof = resolveAsof();
    setLoading(true);
    const requests = await Promise.allSettled([
      getJson<DailyReview>(`/api/v1/market-data/daily-review?index_id=${encodeURIComponent(indexId)}&trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`, signal, 90_000),
      getJson<IndicesOverview>(`/api/v1/market-data/indices/overview?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`, signal, 60_000),
      getJson<SentimentTrend>(`/api/v1/market-data/sentiment/trend?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&lookback_sessions=20`, signal, 60_000),
    ]);
    if (signal.aborted) return;

    const next: OverviewData = { ...emptyOverview };
    const failures: string[] = [];
    const labels = ["每日综合复盘", "多指数全景", "情绪趋势"];
    const assign = <T,>(index: number, setter: (value: T) => void) => {
      const result = requests[index];
      if (result.status === "fulfilled") setter(result.value as T);
      else if ((result.reason as Error)?.name !== "AbortError") {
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
    assign<IndicesOverview>(1, (value) => { next.indicesOverview = value; });
    assign<SentimentTrend>(2, (value) => { next.sentimentTrend = value; });
    setData(next);
    setErrors((prev) => [...failures, ...prev.filter((e) => e.startsWith("行业轮动："))]);
    setLoading(false);
  }, [tradeDate, indexId, resolveAsof]);

  const loadSectors = useCallback(async () => {
    sectorAbortRef.current?.abort();
    const controller = new AbortController();
    sectorAbortRef.current = controller;
    setSectorLoading(true);
    const asof = resolveAsof();
    try {
      const res = await getJson<{ items: SectorRotationItem[] }>(
        `/api/v1/market-data/sectors/rotation?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&limit=20&sort_by=${encodeURIComponent(sectorSortBy)}&benchmark_index_id=${encodeURIComponent(indexId)}`,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setSectors(res.items);
      setErrors((prev) => prev.filter((e) => !e.startsWith("行业轮动：")));
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      setSectors([]);
      setErrors((prev) => [...prev.filter((e) => !e.startsWith("行业轮动：")), `行业轮动：${err instanceof Error ? err.message : "请求失败"}`]);
    } finally {
      if (!controller.signal.aborted) setSectorLoading(false);
    }
  }, [tradeDate, indexId, sectorSortBy, resolveAsof]);

  useEffect(() => {
    void loadOverview();
    void loadSnapshots();
    return () => {
      abortRef.current?.abort();
    };
  }, [loadOverview, loadSnapshots, refreshTick]);

  useEffect(() => {
    void loadSectors();
    return () => {
      sectorAbortRef.current?.abort();
    };
  }, [loadSectors, refreshTick]);

  const saveSnapshot = async () => {
    setSnapshotBusy(true);
    setSnapshotMessage("");
    const query = `index_id=${encodeURIComponent(indexId)}&trade_date=${tradeDate}&asof=${encodeURIComponent(resolveAsof())}`;
    try {
      const report = await getJson<Record<string, unknown>>(`/api/v1/market-data/daily-review?${query}`, undefined, 90_000);
      const result = await postJson<{ created: boolean; snapshot: { snapshot_id: string } }>(
        "/api/v1/market-data/daily-review/snapshots",
        report,
      );
      setSnapshotMessage(
        result.created ? `复盘快照已保存 · ${result.snapshot.snapshot_id.slice(0, 12)}` : "相同快照已存在，无需重复保存。",
      );
      void loadSnapshots();
    } catch (err) {
      setSnapshotMessage(err instanceof Error ? err.message : "保存复盘失败。");
    } finally {
      setSnapshotBusy(false);
    }
  };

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

  const sortMeta = SECTOR_SORT_META[sectorSortBy] ?? SECTOR_SORT_META.return_5d_pct;
  const sectorOption = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis", formatter: sortMeta.isPct ? "{b}<br/>{a}: {c}%" : "{b}<br/>{a}: {c}" },
    grid: { left: 58, right: 24, top: 24, bottom: 56 },
    xAxis: {
      type: "category",
      data: sectors.map((item) => item.sector_name),
      axisLabel: { interval: 0, rotate: 28, color: "#9aa8b8" },
      axisLine: { lineStyle: { color: "#344354" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#9aa8b8", formatter: sortMeta.isPct ? "{value}%" : "{value}" },
      splitLine: { lineStyle: { color: "#263544" } },
    },
    series: [{
      type: "bar",
      name: sortMeta.label,
      data: sectors.map((item) => {
        const val = item[sectorSortBy as keyof SectorRotationItem];
        return typeof val === "number" ? val : null;
      }),
      itemStyle: { borderRadius: [5, 5, 0, 0] },
    }],
  }), [sectors, sectorSortBy, sortMeta]);

  const rawPhase = data.regime?.phase ?? "";
  const regimeLabel = REGIME_LABELS[rawPhase] ?? (rawPhase || (loading ? "加载中…" : "暂无数据"));
  const regimeTone = rawPhase === "hot" || rawPhase === "strong"
    ? "positive"
    : rawPhase === "weak" || rawPhase === "risk_off"
      ? "negative"
      : "normal";

  return (
    <>
      <div className="info-strip" style={{ justifyContent: "space-between" }}>
        <span>{loading ? "正在加载盘面全景数据…" : `严格时点盘面复盘 · 基准 ${indexId} · 交易日 ${tradeDate}`}</span>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          {snapshotMessage && <span className="snapshot-status">{snapshotMessage}</span>}
          <button type="button" className="secondary-button" disabled={snapshotBusy} onClick={() => void saveSnapshot()}>
            {snapshotBusy ? "保存中…" : "保存复盘快照"}
          </button>
          <button type="button" className="secondary-button" onClick={() => { void loadOverview(); void loadSectors(); }}>
            重试刷新
          </button>
        </div>
      </div>

      {errors.length > 0 && (
        <div className="error-strip">
          <strong>部分复盘数据暂不可用</strong>
          <ul>{errors.map((err) => <li key={err}>{err}</li>)}</ul>
        </div>
      )}
      {data.reviewWarnings.length > 0 && (
        <div className="warning-strip">
          <strong>数据质量提醒</strong>
          <ul>{data.reviewWarnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
        </div>
      )}

      <section className="metric-grid">
        <Metric label="市场环境（实验规则）" value={regimeLabel} detail={data.regime?.explanation} tone={regimeTone} />
        <Metric label="上涨家数" value={formatNumber(data.breadth?.advancers, 0)} detail={`下跌 ${formatNumber(data.breadth?.decliners, 0)} · 平盘 ${formatNumber(data.breadth?.unchanged, 0)}`} tone="positive" />
        <Metric label="上涨比例" value={data.breadth?.advance_ratio_pct == null ? "—" : `${formatNumber(data.breadth.advance_ratio_pct)}%`} detail={`统计样本 ${formatNumber(data.breadth?.observed_count, 0)}`} />
        <Metric label={summary?.instrument_coverage?.is_sample_pool ? "成交额（样本池口径）" : "全市场成交额（已观测）"} value={formatMoney(data.activity?.total_turnover)} detail={`成交额覆盖 ${formatNumber(data.activity?.turnover_coverage_pct)}%`} />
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

        <Panel title="行业轮动" hint={sectorLoading ? "排序刷新中…" : "多周期相对强弱 · 严格时点版本"}>
          <div className="quick-chips">
            <span>排序依据：</span>
            {Object.entries(SECTOR_SORT_META).map(([key, meta]) => (
              <button
                key={key}
                type="button"
                className={sectorSortBy === key ? "active-chip" : ""}
                onClick={() => setSectorSortBy(key)}
              >
                {meta.label}
              </button>
            ))}
          </div>
          {sectors.length > 0 ? (
            <>
              <EChart option={sectorOption} style={{ height: 260 }} notMerge />
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th>行业</th><th>1日</th><th>5日</th><th>10日</th><th>20日</th><th>RS5日</th><th>阶段</th></tr>
                  </thead>
                  <tbody>
                    {sectors.slice(0, 12).map((item) => (
                      <tr key={item.sector_id}>
                        <td>{item.sector_name}</td>
                        <td>{item.return_1d_pct == null ? "—" : `${formatNumber(item.return_1d_pct)}%`}</td>
                        <td>{item.return_5d_pct == null ? "—" : `${formatNumber(item.return_5d_pct)}%`}</td>
                        <td>{item.return_10d_pct == null ? "—" : `${formatNumber(item.return_10d_pct)}%`}</td>
                        <td>{item.return_20d_pct == null ? "—" : `${formatNumber(item.return_20d_pct)}%`}</td>
                        <td>{item.rs_5d_pct == null ? "—" : `${formatNumber(item.rs_5d_pct)}%`}</td>
                        <td>{item.rotation_stage ? (STAGE_LABELS[item.rotation_stage] ?? item.rotation_stage) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <div className="empty-state">暂无可用行业数据。需先运行 Sync-FreeData.ps1 -SyncSectors 导入行业主表、成分和日线。</div>
          )}
        </Panel>
      </section>

      <section className="content-grid">
        <Panel title="多指数全景与风格分化" hint="大盘 vs 成长">
          <div className="screen-summary">
            <span>多头 {data.indicesOverview?.bullish_count ?? 0}</span>
            <span>震荡 {data.indicesOverview?.mixed_count ?? 0}</span>
            <span>空头 {data.indicesOverview?.bearish_count ?? 0}</span>
            <span>风格倾向：{data.indicesOverview?.style_divergence.style_bias ? (STYLE_LABELS[data.indicesOverview.style_divergence.style_bias] ?? data.indicesOverview.style_divergence.style_bias) : "—"}</span>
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
                    <td>{TREND_LABELS[item.trend_signal] ?? item.trend_signal}</td>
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
            ? <EChart option={sentimentTrendOption} style={{ height: 260 }} notMerge />
            : <div className="empty-state">暂无情绪时序数据。</div>}
        </Panel>
      </section>

      {snapshots.length > 0 && (
        <Panel title="已保存的盘面复盘快照（最近 10 条）">
          <div className="table-wrap">
            <table>
              <thead><tr><th>快照 ID</th><th>交易日</th><th>基准指数</th><th>截止时间 (asof)</th><th>保存时间</th></tr></thead>
              <tbody>
                {snapshots.map((s) => (
                  <tr key={s.snapshot_id}>
                    <td>{s.snapshot_id.slice(0, 12)}</td>
                    <td>{s.trade_date}</td>
                    <td>{s.index_id}</td>
                    <td>{s.asof.slice(0, 19).replace("T", " ")}</td>
                    <td>{s.created_at.slice(0, 19).replace("T", " ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </>
  );
}
