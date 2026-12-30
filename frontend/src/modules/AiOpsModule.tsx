import { useCallback, useEffect, useRef, useState } from "react";
import {
  getJson,
  postJson,
  type DailyReportContent,
  type DailyReportFile,
  type MagpiePromptTemplate,
  type MagpieReviewResult,
  type MagpieStatus,
  type MultiAgentResearchReport,
  type SyncJobLogItem,
  type WorkbenchHealth,
} from "../api";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";

export function AiOpsModule() {
  const { tradeDate, indexId, resolveAsof, summary, refreshSummary, activeInstrument, refreshTick } = useWorkbench();

  const [agentInstrumentId, setAgentInstrumentId] = useState(activeInstrument || "600519.SH");
  const [agentBenchmarkId, setAgentBenchmarkId] = useState(indexId || "000300.SH");
  const [agentFundamentalSource, setAgentFundamentalSource] = useState("");
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentReport, setAgentReport] = useState<MultiAgentResearchReport | null>(null);
  const [agentError, setAgentError] = useState("");

  const [magpieUrl, setMagpieUrl] = useState("http://127.0.0.1:3425/v1");
  const [magpieEnabled, setMagpieEnabled] = useState<boolean | null>(null);
  const [magpieModels, setMagpieModels] = useState<string[]>([]);
  const [magpieModel, setMagpieModel] = useState("");
  const [magpieReviewType, setMagpieReviewType] = useState<"daily_market" | "stock_deep">("daily_market");
  const [magpieInst, setMagpieInst] = useState(activeInstrument || "600519.SH");
  const [magpieCustom, setMagpieCustom] = useState("");
  const [magpiePrompts, setMagpiePrompts] = useState<MagpiePromptTemplate[]>([]);
  const [magpieResult, setMagpieResult] = useState<MagpieReviewResult | null>(null);
  const [magpieMessage, setMagpieMessage] = useState("");
  const [magpieIsError, setMagpieIsError] = useState(false);
  const [magpieBusy, setMagpieBusy] = useState(false);

  const [dailyReports, setDailyReports] = useState<DailyReportFile[]>([]);
  const [selectedDailyReport, setSelectedDailyReport] = useState<DailyReportContent | null>(null);
  const [dailyOpsBusy, setDailyOpsBusy] = useState(false);
  const [dailyOpsMessage, setDailyOpsMessage] = useState("");

  const [workbenchHealth, setWorkbenchHealth] = useState<WorkbenchHealth | null>(null);
  const [syncJobs, setSyncJobs] = useState<SyncJobLogItem[]>([]);
  const [opsError, setOpsError] = useState("");
  const [initBusy, setInitBusy] = useState(false);

  const reportAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (activeInstrument) {
      setAgentInstrumentId(activeInstrument);
      setMagpieInst(activeInstrument);
    }
  }, [activeInstrument]);

  const loadDailyReports = useCallback(async () => {
    try {
      const items = await getJson<DailyReportFile[]>("/api/v1/research/daily-reports");
      setDailyReports(items);
    } catch (err) {
      setDailyOpsMessage(`读取日报列表失败：${err instanceof Error ? err.message : "请求异常"}`);
    }
  }, []);

  const loadOpsStatus = useCallback(async () => {
    setOpsError("");
    try {
      const [health, jobsRes] = await Promise.all([
        getJson<WorkbenchHealth>("/api/v1/workbench/health"),
        getJson<{ count: number; items: SyncJobLogItem[] }>("/api/v1/workbench/sync/jobs?limit=30"),
      ]);
      setWorkbenchHealth(health);
      setSyncJobs(jobsRes.items);
    } catch (err) {
      setOpsError(err instanceof Error ? err.message : "运维状态读取失败。");
    }
  }, []);

  const loadMagpieConfig = useCallback(async () => {
    try {
      const status = await getJson<MagpieStatus>("/api/v1/research/magpie/status?probe=false");
      setMagpieEnabled(status.enabled);
      setMagpieUrl(status.base_url);
      if (status.default_model) setMagpieModel((prev) => prev || status.default_model || "");
    } catch {
      // ignore initial status check error
    }
  }, []);

  useEffect(() => {
    void loadDailyReports();
    void loadOpsStatus();
    void loadMagpieConfig();
    return () => {
      reportAbortRef.current?.abort();
    };
  }, [loadDailyReports, loadOpsStatus, loadMagpieConfig, refreshTick]);

  const initializeStorage = async () => {
    setInitBusy(true);
    setOpsError("");
    try {
      await postJson<{ status: string }>("/api/v1/system/storage/initialize", {});
      await Promise.all([loadOpsStatus(), refreshSummary()]);
    } catch (err) {
      setOpsError(`初始化存储失败：${err instanceof Error ? err.message : "请求异常"}`);
    } finally {
      setInitBusy(false);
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
    try {
      const result = await postJson<MultiAgentResearchReport>("/api/v1/research/reports/generate", {
        instrument_id: target,
        trade_date: tradeDate,
        asof: resolveAsof(),
        benchmark_index_id: agentBenchmarkId.trim().toUpperCase() || null,
        fundamental_source: agentFundamentalSource.trim() || null,
      });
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

  const probeMagpie = async () => {
    setMagpieBusy(true);
    setMagpieMessage("");
    setMagpieIsError(false);
    try {
      const [status, prompts] = await Promise.all([
        getJson<MagpieStatus>(`/api/v1/research/magpie/status?probe=true&base_url=${encodeURIComponent(magpieUrl)}`),
        getJson<MagpiePromptTemplate[]>("/api/v1/research/magpie/prompts"),
      ]);
      setMagpieEnabled(status.enabled);
      setMagpiePrompts(prompts);
      if (status.reachable) {
        setMagpieModels(status.models);
        if (!magpieModel && status.models.length > 0) setMagpieModel(status.models[0]);
        setMagpieMessage(`已连接 Magpie，发现 ${status.models.length} 个可用模型。`);
      } else {
        setMagpieIsError(true);
        setMagpieMessage(`Magpie 暂不可达：${status.error ?? "请确认本地 Magpie 已启动"}`);
      }
    } catch (error) {
      setMagpieIsError(true);
      setMagpieMessage(error instanceof Error ? error.message : "探测 Magpie 失败。");
    } finally {
      setMagpieBusy(false);
    }
  };

  const runMagpieLlmReview = async () => {
    setMagpieBusy(true);
    setMagpieMessage("");
    setMagpieIsError(false);
    setMagpieResult(null);
    try {
      const result = await postJson<MagpieReviewResult>("/api/v1/research/magpie/review", {
        trade_date: tradeDate,
        asof: resolveAsof(),
        review_type: magpieReviewType,
        model: magpieModel.trim() || null,
        instrument_id: magpieReviewType === "stock_deep" ? magpieInst.trim().toUpperCase() : null,
        custom_instructions: magpieCustom.trim() || null,
        base_url: magpieUrl.trim() || null,
      });
      setMagpieResult(result);
      setMagpieMessage(`复盘完成（模型 ${result.model}），已保存为 ${result.saved_filename}`);
    } catch (error) {
      setMagpieIsError(true);
      setMagpieMessage(error instanceof Error ? error.message : "大模型复盘失败。");
    } finally {
      setMagpieBusy(false);
    }
  };

  const generateDailyOpsReport = async () => {
    setDailyOpsBusy(true);
    setDailyOpsMessage("");
    try {
      const result = await postJson<DailyReportContent>("/api/v1/research/daily-reports/generate", {
        trade_date: tradeDate,
        asof: resolveAsof(),
        top_n: 3,
      });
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
    reportAbortRef.current?.abort();
    const controller = new AbortController();
    reportAbortRef.current = controller;
    try {
      const result = await getJson<DailyReportContent>(
        `/api/v1/research/daily-reports/${encodeURIComponent(filename)}`,
        controller.signal,
      );
      if (!controller.signal.aborted) setSelectedDailyReport(result);
    } catch (error) {
      if ((error as Error)?.name === "AbortError") return;
      setDailyOpsMessage(error instanceof Error ? error.message : "读取日报失败。");
    }
  };

  const rowCounts = summary?.row_counts ?? {};

  return (
    <>
      <Panel title="AI 多智能体投研工作台" hint="确定性计算 · 多角色协作 · 多空辩论 · 证据核验">
        <div className="sample-upload">
          <label>研究标的
            <input value={agentInstrumentId} onChange={(e) => setAgentInstrumentId(e.target.value.toUpperCase())} placeholder="600519.SH" />
          </label>
          <label>基准指数
            <input value={agentBenchmarkId} onChange={(e) => setAgentBenchmarkId(e.target.value.toUpperCase())} placeholder="000300.SH" />
          </label>
          <label>财报数据源（可选）
            <select value={agentFundamentalSource} onChange={(e) => setAgentFundamentalSource(e.target.value)}>
              <option value="">自动/留空</option>
              {(summary?.financial_sources ?? []).map((src) => <option key={src} value={src}>{src}</option>)}
            </select>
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
            <div className="agent-grid">
              <article className="agent-card">
                <div className="agent-card-head"><strong>多空辩论 · 多方论据</strong></div>
                {agentReport.debate.bull_thesis.length > 0
                  ? agentReport.debate.bull_thesis.map((t) => <small key={t}>+ {t}</small>)
                  : <small>暂无多方论据</small>}
              </article>
              <article className="agent-card">
                <div className="agent-card-head"><strong>多空辩论 · 空方论据</strong></div>
                {agentReport.debate.bear_thesis.length > 0
                  ? agentReport.debate.bear_thesis.map((t) => <small key={t}>- {t}</small>)
                  : <small>暂无空方论据</small>}
              </article>
            </div>
            <div className="subtle-note">
              <strong>风控意见：</strong>{agentReport.risk_review.position_guidance}
              {agentReport.risk_review.risk_flags.length > 0 && ` · 风险项：${agentReport.risk_review.risk_flags.join(" / ")}`}
            </div>
            {agentReport.evidence.length > 0 && (
              <details className="subtle-note">
                <summary>查看核验证据明细（{agentReport.evidence.length} 条）</summary>
                <div className="table-wrap" style={{ marginTop: 8 }}>
                  <table>
                    <thead><tr><th>ID</th><th>来源</th><th>指标</th><th>数值</th><th>说明</th></tr></thead>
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
            )}
          </>
        )}
      </Panel>

      <Panel title="Magpie 大模型复盘工作台" hint="OpenAI 兼容本地网关（默认 127.0.0.1:3425/v1）">
        {magpieEnabled === false && (
          <div className="warning-strip">
            <strong>Magpie 网关未启用</strong>
            <span>请在项目根目录 .env 中设置 <code>AGU_MAGPIE_ENABLED=true</code> 并重启服务后使用。</span>
          </div>
        )}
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
            <input value={magpieCustom} onChange={(e) => setMagpieCustom(e.target.value)} />
          </label>
          <div className="toggle-row">
            <button type="button" className="secondary-button" disabled={magpieBusy} onClick={() => void probeMagpie()}>
              探测 Magpie 模型
            </button>
            <button type="button" disabled={magpieBusy || magpieEnabled === false} onClick={() => void runMagpieLlmReview()}>
              {magpieBusy ? "复盘生成中…" : "执行大模型复盘"}
            </button>
          </div>
        </div>
        {magpieMessage && <div className={magpieIsError ? "error-strip" : "subtle-note"}>{magpieMessage}</div>}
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
            <summary>已保存提示词模板（{magpiePrompts.length} 份）</summary>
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
              <thead><tr><th>日报文件</th><th>交易日</th><th>大小(字节)</th><th>操作</th></tr></thead>
              <tbody>
                {dailyReports.map((item) => (
                  <tr key={item.filename}>
                    <td>{item.filename}</td>
                    <td>{item.trade_date}</td>
                    <td>{item.size_bytes.toLocaleString("zh-CN")}</td>
                    <td><button type="button" className="secondary-button" onClick={() => void openDailyReport(item.filename)}>预览</button></td>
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

      <Panel title="SQLite 元数据健康与同步任务日志" hint="包含每日盘后一键同步与命令行同步任务记录">
        <div className="screen-summary">
          <button type="button" className="secondary-button" onClick={() => void loadOpsStatus()}>刷新运维状态</button>
          {workbenchHealth && !workbenchHealth.duckdb_exists && (
            <button type="button" disabled={initBusy} onClick={() => void initializeStorage()}>
              {initBusy ? "初始化中…" : "初始化 DuckDB 存储"}
            </button>
          )}
          {workbenchHealth && (
            <>
              <span>SQLite 模式：{workbenchHealth.meta_sqlite.journal_mode ?? "未初始化"}</span>
              <span>DuckDB：{workbenchHealth.duckdb_exists ? "就绪" : "未初始化"}</span>
            </>
          )}
        </div>
        {opsError && <div className="error-strip">{opsError}</div>}
        <div className="table-wrap">
          <table>
            <thead><tr><th>任务 ID</th><th>类型</th><th>状态</th><th>开始时间</th><th>完成时间</th><th>错误</th></tr></thead>
            <tbody>
              {syncJobs.map((j) => (
                <tr key={j.job_id}>
                  <td>{j.job_id}</td>
                  <td>{j.job_type}</td>
                  <td className={j.status === "succeeded" ? "positive-cell" : j.status === "failed" ? "negative-cell" : ""}>{j.status}</td>
                  <td>{j.started_at.slice(0, 19).replace("T", " ")}</td>
                  <td>{j.finished_at ? j.finished_at.slice(0, 19).replace("T", " ") : "—"}</td>
                  <td><small>{j.error_message ?? "—"}</small></td>
                </tr>
              ))}
              {syncJobs.length === 0 && <tr><td colSpan={6}>暂无同步任务记录。</td></tr>}
            </tbody>
          </table>
        </div>
      </Panel>

      <Panel title="数据资产与质量" hint="本地 DuckDB · 只读概览">
        <div className="asset-summary">
          <div><span>日线起始日期</span><strong>{summary?.daily_bars_start ?? "—"}</strong></div>
          <div><span>日线最新日期</span><strong>{summary?.daily_bars_end ?? "—"}</strong></div>
          <div><span>数据库位置</span><strong className="path-value">{summary?.database_path ?? "尚未初始化"}</strong></div>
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
  );
}
