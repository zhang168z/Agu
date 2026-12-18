import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import type { EChartsOption } from "echarts";
import ReactECharts from "echarts-for-react";
import {
  getJson,
  type LimitLadder,
  type MarketActivity,
  type MarketBreadth,
  type MarketDataSummary,
  type MarketLimits,
  type MarketRegime,
  type SectorRotationItem,
  type TurnoverExpansion,
  type TechnicalScreen,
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
  technical: TechnicalScreen | null;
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
  technical: null,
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

function formatMoney(value: string | null | undefined): string {
  if (value == null) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  if (Math.abs(number) >= 100_000_000) return `${(number / 100_000_000).toFixed(2)} 亿`;
  if (Math.abs(number) >= 10_000) return `${(number / 10_000).toFixed(2)} 万`;
  return number.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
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
  const [tradeDate, setTradeDate] = useState(shanghaiToday);
  const [asofTime, setAsofTime] = useState("15:30");
  const [indexId, setIndexId] = useState("000001.SH");
  const [data, setData] = useState<DashboardData>(emptyData);
  const [errors, setErrors] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    setErrors([]);
    const asof = `${tradeDate}T${asofTime}:00+08:00`;
    const requests = await Promise.allSettled([
      getJson<MarketDataSummary>("/api/v1/market-data/summary"),
      getJson<MarketBreadth>(`/api/v1/market-data/breadth?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`),
      getJson<MarketActivity>(`/api/v1/market-data/activity?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`),
      getJson<TurnoverExpansion>(`/api/v1/market-data/activity/turnover-expansion?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`),
      getJson<MarketLimits>(`/api/v1/market-data/limits/summary?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`),
      getJson<LimitLadder>(`/api/v1/market-data/limits/ladder?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&lookback_sessions=20`),
      getJson<MarketRegime>(`/api/v1/market-data/regime/summary?index_id=${encodeURIComponent(indexId)}&trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}`),
      getJson<{ items: SectorRotationItem[] }>(`/api/v1/market-data/sectors/rotation?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&limit=20`),
      getJson<TechnicalScreen>(`/api/v1/market-data/screening/technical?trade_date=${tradeDate}&asof=${encodeURIComponent(asof)}&limit=50&lookback_sessions=120`),
    ]);
    const next: DashboardData = { ...emptyData };
    const labels = [
      "存储概览", "市场宽度", "成交额", "成交额扩张", "涨跌停统计",
      "连板梯队", "市场环境", "行业轮动", "技术初筛",
    ];
    const failures: string[] = [];
    const assign = <T,>(index: number, setter: (value: T) => void) => {
      const result = requests[index];
      if (result.status === "fulfilled") setter(result.value as T);
      else failures.push(`${labels[index]}：${result.reason instanceof Error ? result.reason.message : "请求失败"}`);
    };
    assign<MarketDataSummary>(0, (value) => { next.summary = value; });
    assign<MarketBreadth>(1, (value) => { next.breadth = value; });
    assign<MarketActivity>(2, (value) => { next.activity = value; });
    assign<TurnoverExpansion>(3, (value) => { next.expansion = value; });
    assign<MarketLimits>(4, (value) => { next.limits = value; });
    assign<LimitLadder>(5, (value) => { next.ladder = value; });
    assign<MarketRegime>(6, (value) => { next.regime = value; });
    assign<{ items: SectorRotationItem[] }>(7, (value) => { next.sectors = value.items; });
    assign<TechnicalScreen>(8, (value) => { next.technical = value; });
    setData(next);
    setErrors(failures);
    setLoading(false);
  }, [tradeDate, asofTime, indexId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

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

      <section className="hero">
        <div>
          <div className="eyebrow">MARKET OVERVIEW / POINT-IN-TIME</div>
          <h1>市场全景</h1>
          <p>所有指标按指定交易日与信息截止时间计算；缺失数据不自动填零。</p>
        </div>
        <form className="query-bar" onSubmit={(event) => { event.preventDefault(); void refresh(); }}>
          <label>交易日<input type="date" value={tradeDate} onChange={(event) => setTradeDate(event.target.value)} /></label>
          <label>信息截止<input type="time" value={asofTime} onChange={(event) => setAsofTime(event.target.value)} /></label>
          <label>基准指数<input value={indexId} onChange={(event) => setIndexId(event.target.value.toUpperCase())} /></label>
          <button type="submit" disabled={loading}>{loading ? "更新中…" : "刷新数据"}</button>
        </form>
      </section>

      {errors.length > 0 && (
        <div className="error-strip">
          <strong>部分数据暂不可用</strong>
          <ul>{errors.map((error) => <li key={error}>{error}</li>)}</ul>
        </div>
      )}

      <section className="metric-grid">
        <Metric label="市场环境（实验规则）" value={regimeLabel} detail={data.regime?.explanation} tone={regimeTone} />
        <Metric label="上涨家数" value={formatNumber(data.breadth?.advancers, 0)} detail={`下跌 ${formatNumber(data.breadth?.decliners, 0)} · 平盘 ${formatNumber(data.breadth?.unchanged, 0)}`} tone="positive" />
        <Metric label="上涨比例" value={data.breadth?.advance_ratio_pct == null ? "—" : `${formatNumber(data.breadth.advance_ratio_pct)}%`} detail={`统计样本 ${formatNumber(data.breadth?.observed_count, 0)}`} />
        <Metric label="全市场成交额（已观测）" value={formatMoney(data.activity?.total_turnover)} detail={`成交额覆盖 ${formatNumber(data.activity?.turnover_coverage_pct)}%`} />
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

        <Panel title="行业轮动" hint="按 5 日涨跌幅排序">
          {data.sectors.length > 0
            ? <ReactECharts option={sectorOption} style={{ height: 330 }} notMerge />
            : <div className="empty-state">暂无可用行业数据。需先导入行业主表、历史成分和行业日线。</div>}
        </Panel>
      </section>


      <Panel
        title="技术面候选初筛"
        hint="规则评分 · 不是买卖信号 · 非历史回测池"
      >
        <div className="screen-summary">
          <span>观测股票 {formatNumber(data.technical?.observed_instruments, 0)}</span>
          <span>合格样本 {formatNumber(data.technical?.eligible_instruments, 0)}</span>
          <span>因历史不足或数据滞后排除 {formatNumber(data.technical?.excluded_instruments, 0)}</span>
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
                    <small>{item.instrument_id}</small>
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
        <div className="subtle-note">
          {data.technical?.universe_basis ?? "技术筛选结果尚未加载。"}
        </div>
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

      <footer>
        Agu 是研究与分析工具，不执行自动交易。数据源许可、历史规则完整性和市场覆盖率须在生产使用前单独验收。
      </footer>
    </main>
  );
}
