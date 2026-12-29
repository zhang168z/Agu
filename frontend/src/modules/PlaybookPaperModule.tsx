import { useCallback, useEffect, useState } from "react";
import {
  getJson,
  patchJson,
  postJson,
  putJson,
  type JournalAttributionResult,
  type JournalOrderTag,
  type PaperAccount,
  type PaperAccountSummary,
  type PaperOrder,
  type PositionSizeResult,
  type TradePlaybookItem,
} from "../api";
import { Metric } from "../components/Metric";
import { Panel } from "../components/Panel";
import { useWorkbench } from "../context";
import { formatMoney, formatPercentText } from "../format";

export function PlaybookPaperModule() {
  const { tradeDate, activeInstrument, selectInstrument } = useWorkbench();

  // Paper trading state
  const [paperAccounts, setPaperAccounts] = useState<PaperAccount[]>([]);
  const [paperSelectedId, setPaperSelectedId] = useState("");
  const [paperSummary, setPaperSummary] = useState<PaperAccountSummary | null>(null);
  const [paperOrders, setPaperOrders] = useState<PaperOrder[]>([]);
  const [paperNewName, setPaperNewName] = useState("主研究模拟账户");
  const [paperNewCash, setPaperNewCash] = useState("1000000");
  const [paperOrderInst, setPaperOrderInst] = useState(activeInstrument || "600519.SH");
  const [paperOrderSide, setPaperOrderSide] = useState<"buy" | "sell">("buy");
  const [paperOrderQty, setPaperOrderQty] = useState("100");
  const [paperOrderPrice, setPaperOrderPrice] = useState("1500");
  const [paperOrderNotes, setPaperOrderNotes] = useState("");
  const [paperMessage, setPaperMessage] = useState("");
  const [paperBusy, setPaperBusy] = useState(false);

  // If-Then Playbooks (SQLite WAL)
  const [playbooks, setPlaybooks] = useState<TradePlaybookItem[]>([]);
  const [pbInst, setPbInst] = useState(activeInstrument || "600519.SH");
  const [pbThesis, setPbThesis] = useState("");
  const [pbEntry, setPbEntry] = useState("");
  const [pbStop, setPbStop] = useState("");
  const [pbTarget, setPbTarget] = useState("");
  const [pbInvalid, setPbInvalid] = useState("");
  const [pbMessage, setPbMessage] = useState("");

  // R-multiple Position Sizer
  const [szInst, setSzInst] = useState(activeInstrument || "600519.SH");
  const [szEquity, setSzEquity] = useState("1000000");
  const [szRiskPct, setSzRiskPct] = useState("0.01");
  const [szEntry, setSzEntry] = useState("1500");
  const [szStop, setSzStop] = useState("1440");
  const [szTarget, setSzTarget] = useState("1620");
  const [szResult, setSzResult] = useState<PositionSizeResult | null>(null);
  const [szError, setSzError] = useState("");

  // Journal order tags & attribution
  const [orderTags, setOrderTags] = useState<Record<string, JournalOrderTag>>({});
  const [attribution, setAttribution] = useState<JournalAttributionResult | null>(null);
  const [tagDraftOrderId, setTagDraftOrderId] = useState("");
  const [tagStrategy, setTagStrategy] = useState("");
  const [tagDiscipline, setTagDiscipline] = useState("");
  const [tagEmotion, setTagEmotion] = useState("");
  const [tagMessage, setTagMessage] = useState("");

  useEffect(() => {
    if (activeInstrument) {
      setPaperOrderInst(activeInstrument);
      setPbInst(activeInstrument);
      setSzInst(activeInstrument);
    }
  }, [activeInstrument]);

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
        setSzEquity(String(sum.total_equity));
      } else {
        setPaperSummary(null);
        setPaperOrders([]);
      }
    } catch (error) {
      setPaperMessage(error instanceof Error ? error.message : "模拟账户读取失败。");
    }
  }, [paperSelectedId]);

  const loadPlaybooks = useCallback(async () => {
    try {
      const res = await getJson<{ count: number; items: TradePlaybookItem[] }>("/api/v1/workbench/playbooks?limit=50");
      setPlaybooks(res.items);
    } catch (err) {
      setPbMessage(err instanceof Error ? err.message : "剧本读取失败。");
    }
  }, []);

  const loadJournal = useCallback(async () => {
    try {
      const [tagsRes, attrRes] = await Promise.all([
        getJson<{ count: number; items: Record<string, JournalOrderTag> }>("/api/v1/workbench/journal/orders/tags"),
        getJson<JournalAttributionResult>("/api/v1/workbench/journal/attribution"),
      ]);
      setOrderTags(tagsRes.items);
      setAttribution(attrRes);
    } catch (err) {
      setTagMessage(err instanceof Error ? err.message : "归因数据读取失败。");
    }
  }, []);

  useEffect(() => {
    void loadPaperAccounts();
    void loadPlaybooks();
    void loadJournal();
    // Load once on module mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
      await loadJournal();
    } catch (error) {
      setPaperMessage(error instanceof Error ? error.message : "下单失败。");
    } finally {
      setPaperBusy(false);
    }
  };

  const createPlaybook = async () => {
    if (!pbInst.trim() || !pbThesis.trim()) {
      setPbMessage("请填写证券代码和交易逻辑。");
      return;
    }
    setPbMessage("");
    try {
      await postJson<TradePlaybookItem>("/api/v1/workbench/playbooks", {
        trade_date: tradeDate,
        instrument_id: pbInst.trim().toUpperCase(),
        thesis: pbThesis.trim(),
        entry_trigger: pbEntry.trim() || null,
        stop_loss: pbStop.trim() || null,
        target_price: pbTarget.trim() || null,
        invalidation_rule: pbInvalid.trim() || null,
      });
      setPbThesis("");
      setPbEntry("");
      setPbStop("");
      setPbTarget("");
      setPbInvalid("");
      setPbMessage("已保存盘前剧本。");
      await loadPlaybooks();
    } catch (err) {
      setPbMessage(err instanceof Error ? err.message : "创建剧本失败。");
    }
  };

  const updatePlaybookStatus = async (playbookId: string, status: TradePlaybookItem["status"]) => {
    try {
      await patchJson(`/api/v1/workbench/playbooks/${playbookId}`, { status });
      await loadPlaybooks();
    } catch (err) {
      setPbMessage(err instanceof Error ? err.message : "状态更新失败。");
    }
  };

  const runPositionSizer = async () => {
    setSzError("");
    try {
      const res = await postJson<PositionSizeResult>("/api/v1/paper-trading/position-size", {
        instrument_id: szInst.trim().toUpperCase(),
        total_equity: szEquity.trim(),
        risk_pct: szRiskPct.trim(),
        entry_price: szEntry.trim(),
        stop_loss_price: szStop.trim(),
        target_price: szTarget.trim() || null,
      });
      setSzResult(res);
    } catch (err) {
      setSzResult(null);
      setSzError(err instanceof Error ? err.message : "仓位计算失败。");
    }
  };

  const saveOrderTag = async () => {
    if (!tagDraftOrderId.trim()) {
      setTagMessage("请先在下方委托表中点击「打标签」选择一笔成交单。");
      return;
    }
    setTagMessage("");
    try {
      await putJson(`/api/v1/workbench/journal/orders/${encodeURIComponent(tagDraftOrderId)}/tags`, {
        strategy_tag: tagStrategy.trim() || null,
        discipline_tag: tagDiscipline.trim() || null,
        emotion_tag: tagEmotion.trim() || null,
      });
      setTagMessage(`已保存委托 ${tagDraftOrderId} 标签`);
      await loadJournal();
    } catch (err) {
      setTagMessage(err instanceof Error ? err.message : "标签保存失败。");
    }
  };

  return (
    <>
      <Panel title="If-Then 盘前交易剧本（SQLite WAL）" hint="提前写明触发条件、止损与失效规则">
        <div className="sample-upload">
          <label>证券代码
            <input value={pbInst} onChange={(e) => setPbInst(e.target.value.toUpperCase())} />
          </label>
          <label className="sample-wide">核心逻辑
            <input value={pbThesis} onChange={(e) => setPbThesis(e.target.value)} placeholder="如：回踩20日线缩量企稳" />
          </label>
          <label>入场触发
            <input value={pbEntry} onChange={(e) => setPbEntry(e.target.value)} placeholder="如：站稳1500且放量" />
          </label>
          <label>止损位
            <input value={pbStop} onChange={(e) => setPbStop(e.target.value)} />
          </label>
          <label>目标位
            <input value={pbTarget} onChange={(e) => setPbTarget(e.target.value)} />
          </label>
          <label>失效条件
            <input value={pbInvalid} onChange={(e) => setPbInvalid(e.target.value)} />
          </label>
          <button type="button" onClick={() => void createPlaybook()}>
            新增剧本（{tradeDate}）
          </button>
        </div>
        {pbMessage && <div className="subtle-note">{pbMessage}</div>}
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>日期</th><th>代码</th><th>逻辑</th><th>触发 / 止损 / 目标</th><th>状态</th><th>流转</th></tr>
            </thead>
            <tbody>
              {playbooks.map((pb) => (
                <tr key={pb.playbook_id}>
                  <td>{pb.trade_date}</td>
                  <td>
                    <button type="button" className="secondary-button" onClick={() => selectInstrument(pb.instrument_id)}>
                      {pb.instrument_id}
                    </button>
                  </td>
                  <td>{pb.thesis}</td>
                  <td><small>{pb.entry_trigger ?? "—"} / {pb.stop_loss ?? "—"} / {pb.target_price ?? "—"}</small></td>
                  <td>{pb.status}</td>
                  <td style={{ display: "flex", gap: 4 }}>
                    {(["planned", "triggered", "executed", "cancelled"] as const).map((st) => (
                      <button
                        key={st}
                        type="button"
                        className="secondary-button"
                        disabled={pb.status === st}
                        onClick={() => void updatePlaybookStatus(pb.playbook_id, st)}
                      >
                        {st}
                      </button>
                    ))}
                  </td>
                </tr>
              ))}
              {playbooks.length === 0 && <tr><td colSpan={6}>暂无盘前剧本。</td></tr>}
            </tbody>
          </table>
        </div>
      </Panel>

      <Panel title="R 倍数以损定仓计算器" hint="科创板自动 200 股起买 · 一键填入下方模拟委托">
        <div className="sample-upload">
          <label>证券代码
            <input value={szInst} onChange={(e) => setSzInst(e.target.value.toUpperCase())} />
          </label>
          <label>账户总权益
            <input inputMode="decimal" value={szEquity} onChange={(e) => setSzEquity(e.target.value)} />
          </label>
          <label>单笔风险比例
            <input inputMode="decimal" value={szRiskPct} onChange={(e) => setSzRiskPct(e.target.value)} placeholder="0.01 = 1%" />
          </label>
          <label>入场价
            <input inputMode="decimal" value={szEntry} onChange={(e) => setSzEntry(e.target.value)} />
          </label>
          <label>止损价
            <input inputMode="decimal" value={szStop} onChange={(e) => setSzStop(e.target.value)} />
          </label>
          <label>目标价（可选）
            <input inputMode="decimal" value={szTarget} onChange={(e) => setSzTarget(e.target.value)} />
          </label>
          <button type="button" onClick={() => void runPositionSizer()}>计算建议仓位</button>
        </div>
        {szError && <div className="error-strip">{szError}</div>}
        {szResult && (
          <div className="screen-summary">
            <span>建议股数：<strong>{szResult.recommended_shares} 股</strong>{szResult.is_star_market ? "（科创板）" : ""}</span>
            <span>风险预算：{formatMoney(szResult.risk_budget)}</span>
            <span>预估最大亏损：{formatMoney(szResult.estimated_max_loss)}</span>
            <span>名义仓位：{formatMoney(szResult.position_notional)}（{szResult.position_weight_pct}%）</span>
            <span>盈亏比：{szResult.reward_risk_ratio ?? "—"}</span>
            <button
              type="button"
              className="secondary-button"
              disabled={szResult.recommended_shares <= 0}
              onClick={() => {
                setPaperOrderInst(szResult.instrument_id);
                setPaperOrderSide("buy");
                setPaperOrderQty(String(szResult.recommended_shares));
                setPaperOrderPrice(String(szResult.entry_price));
              }}
            >
              按建议股数填入下单
            </button>
          </div>
        )}
      </Panel>

      <Panel title="模拟交易与风控工作台" hint="虚拟账户 · A 股 T+1 与仓位风控 · 绝不连接券商实盘">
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
                  <tr><th>日期</th><th>代码</th><th>方向</th><th>数量</th><th>价格</th><th>状态 / 原因</th><th>费用</th><th>已实现盈亏</th><th>标签</th></tr>
                </thead>
                <tbody>
                  {paperOrders.map((ord) => {
                    const tag = orderTags[ord.order_id];
                    return (
                      <tr key={ord.order_id}>
                        <td>{ord.trade_date}</td>
                        <td>{ord.instrument_id}</td>
                        <td>{ord.side}</td>
                        <td>{ord.quantity}</td>
                        <td>{Number(ord.price).toFixed(2)}</td>
                        <td className={ord.status === "filled" ? "positive-cell" : "negative-cell"}>
                          {ord.status === "filled" ? "成交" : `拒单: ${ord.reason ?? ""}`}
                        </td>
                        <td>{ord.total_fees}</td>
                        <td>{ord.realized_pnl == null ? "—" : ord.realized_pnl}</td>
                        <td>
                          <small>{tag ? [tag.strategy_tag, tag.discipline_tag].filter(Boolean).join(" / ") : "—"}</small>
                          <button
                            type="button"
                            className="secondary-button"
                            style={{ marginLeft: 6, padding: "2px 6px" }}
                            onClick={() => {
                              setTagDraftOrderId(ord.order_id);
                              setTagStrategy(tag?.strategy_tag ?? "");
                              setTagDiscipline(tag?.discipline_tag ?? "");
                              setTagEmotion(tag?.emotion_tag ?? "");
                            }}
                          >
                            打标签
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {paperOrders.length === 0 && <tr><td colSpan={9}>暂无模拟委托记录。</td></tr>}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Panel>

      <Panel title="交割单复盘标签与胜率归因" hint="SQLite 标签 + DuckDB 已平仓盈亏聚合">
        <div className="sample-upload">
          <label>委托 ID
            <input value={tagDraftOrderId} onChange={(e) => setTagDraftOrderId(e.target.value)} placeholder="点击上方「打标签」填入" />
          </label>
          <label>策略标签
            <input value={tagStrategy} onChange={(e) => setTagStrategy(e.target.value)} placeholder="如：突破 / 回踩" />
          </label>
          <label>纪律标签
            <input value={tagDiscipline} onChange={(e) => setTagDiscipline(e.target.value)} placeholder="如：按计划 / 追高" />
          </label>
          <label>情绪标签
            <input value={tagEmotion} onChange={(e) => setTagEmotion(e.target.value)} placeholder="如：冷静 / FOMO" />
          </label>
          <button type="button" onClick={() => void saveOrderTag()}>保存标签</button>
        </div>
        {tagMessage && <div className="subtle-note">{tagMessage}</div>}
        <div className="screen-summary">
          <span>已平仓成交：{attribution?.closed_trades ?? 0} 笔</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>维度 / 标签</th><th>交易数</th><th>胜 / 负</th><th>胜率</th><th>累计盈亏</th><th>盈亏比</th></tr>
            </thead>
            <tbody>
              {(attribution?.by_strategy ?? []).map((b) => (
                <tr key={`s-${b.label}`}>
                  <td>策略：{b.label}</td>
                  <td>{b.trades}</td>
                  <td>{b.wins} / {b.losses}</td>
                  <td>{b.win_rate_pct.toFixed(2)}%</td>
                  <td>{b.total_pnl.toFixed(2)}</td>
                  <td>{b.profit_factor ?? "—"}</td>
                </tr>
              ))}
              {(attribution?.by_discipline ?? []).map((b) => (
                <tr key={`d-${b.label}`}>
                  <td>纪律：{b.label}</td>
                  <td>{b.trades}</td>
                  <td>{b.wins} / {b.losses}</td>
                  <td>{b.win_rate_pct.toFixed(2)}%</td>
                  <td>{b.total_pnl.toFixed(2)}</td>
                  <td>{b.profit_factor ?? "—"}</td>
                </tr>
              ))}
              {(attribution?.closed_trades ?? 0) === 0 && (
                <tr><td colSpan={6}>暂无已平仓模拟成交记录。</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Panel>
    </>
  );
}
