"""Deterministic, evidence-verified multi-agent A-share research system.

Design principle: programs calculate, specialist roles interpret, and a
deterministic auditor verifies that every cited evidence_id exists in the
attached evidence table. Missing data is explicitly reported as
``insufficient_data`` rather than fabricated.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime

import duckdb

from agu.financial_reports import query_financial_reports_asof
from agu.fundamental_analysis import build_fundamental_snapshot
from agu.market_sentiment import calculate_indices_overview, calculate_sentiment_trend
from agu.technical_analysis import calculate_technical_analysis

_DISCLAIMER = (
    "本报告由本地确定性多角色研究引擎基于历史时点数据生成，"
    "所有结论均可追溯至附带证据表；仅用于投资研究辅助，不构成任何买卖建议。"
)


@dataclass(frozen=True, slots=True)
class ResearchEvidence:
    evidence_id: str
    source_module: str
    metric: str
    value: str
    asof: str
    note: str


@dataclass(frozen=True, slots=True)
class AgentOpinion:
    role_id: str
    role_name: str
    stance: str
    confidence: str
    summary: str
    key_points: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DebateRound:
    bull_thesis: tuple[str, ...]
    bear_thesis: tuple[str, ...]
    bull_evidence_ids: tuple[str, ...]
    bear_evidence_ids: tuple[str, ...]
    balance_assessment: str


@dataclass(frozen=True, slots=True)
class RiskReview:
    risk_level: str
    risk_flags: tuple[str, ...]
    position_guidance: str
    blocking_issues: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvidenceAudit:
    passed: bool
    total_evidence_items: int
    cited_evidence_ids: int
    dangling_citations: tuple[str, ...]
    numeric_integrity: str


@dataclass(frozen=True, slots=True)
class MultiAgentResearchReport:
    report_id: str
    instrument_id: str
    instrument_name: str | None
    trade_date: date
    asof: datetime
    benchmark_index_id: str | None
    mode: str
    overall_stance: str
    conviction_score: int
    executive_summary: str
    analyst_opinions: tuple[AgentOpinion, ...]
    debate: DebateRound
    risk_review: RiskReview
    evidence: tuple[ResearchEvidence, ...]
    audit: EvidenceAudit
    markdown_report: str
    warnings: tuple[str, ...]
    disclaimer: str = _DISCLAIMER


def _add_ev(
    evidence: list[ResearchEvidence],
    counter: list[int],
    *,
    source_module: str,
    metric: str,
    value: str,
    asof_iso: str,
    note: str = "",
) -> str:
    counter[0] += 1
    ev_id = f"E{counter[0]:03d}"
    evidence.append(
        ResearchEvidence(
            evidence_id=ev_id,
            source_module=source_module,
            metric=metric,
            value=value,
            asof=asof_iso,
            note=note,
        )
    )
    return ev_id


def _is_st_name(name: str | None) -> bool:
    if not name:
        return False
    upper = name.upper()
    return upper.startswith("ST") or upper.startswith("*ST") or "退市" in name


def _render_markdown(
    *,
    report_id: str,
    instrument_id: str,
    instrument_name: str | None,
    trade_date: date,
    asof_iso: str,
    benchmark_index_id: str | None,
    overall_stance: str,
    conviction_score: int,
    executive_summary: str,
    analysts: tuple[AgentOpinion, ...],
    debate: DebateRound,
    risk_review: RiskReview,
    evidence: tuple[ResearchEvidence, ...],
    audit: EvidenceAudit,
    warnings: tuple[str, ...],
) -> str:
    title_name = f"{instrument_name}（{instrument_id}）" if instrument_name else instrument_id
    lines = [
        f"# 多智能体投研报告：{title_name}",
        "",
        f"- 报告编号：`{report_id}`",
        f"- 交易日期：`{trade_date.isoformat()}`",
        f"- 数据截止（asof）：`{asof_iso}`",
        f"- 相对基准：`{benchmark_index_id or '无'}`",
        f"- 综合立场：`{overall_stance}`（确定性评分：`{conviction_score}` / -100~100）",
        f"- 证据核验：`{'通过' if audit.passed else '未通过'}`"
        f"（共 {audit.total_evidence_items} 条，引用 {audit.cited_evidence_ids} 条）",
        "",
        "## 执行摘要",
        "",
        executive_summary,
        "",
        "## 专业分析师观点",
        "",
    ]
    for op in analysts:
        lines.append(
            f"### {op.role_name}（立场：`{op.stance}` / 置信度：`{op.confidence}`）"
        )
        lines.append("")
        lines.append(op.summary)
        for pt in op.key_points:
            lines.append(f"- {pt}")
        if op.evidence_ids:
            lines.append(f"- 引用证据：{', '.join(op.evidence_ids)}")
        lines.append("")

    lines.extend(["## 多空辩论", "", "### 多头论据"])
    if debate.bull_thesis:
        lines.extend(f"- {item}" for item in debate.bull_thesis)
    else:
        lines.append("- 当前可用数据下暂无显著多头论据。")
    lines.extend(["", "### 空头论据"])
    if debate.bear_thesis:
        lines.extend(f"- {item}" for item in debate.bear_thesis)
    else:
        lines.append("- 当前可用数据下暂无显著空头论据。")
    lines.extend(["", f"**平衡评估**：{debate.balance_assessment}", ""])

    lines.extend(
        [
            "## 风险控制审查",
            "",
            f"- 风险等级：`{risk_review.risk_level}`",
            f"- 仓位框架参考：{risk_review.position_guidance}",
        ]
    )
    if risk_review.risk_flags:
        lines.append(f"- 风险提示：{', '.join(risk_review.risk_flags)}")
    if risk_review.blocking_issues:
        lines.append(f"- 数据/合规阻断：{', '.join(risk_review.blocking_issues)}")
    lines.append("")

    if warnings:
        lines.extend(["## 数据质量提示", ""])
        lines.extend(f"- {w}" for w in warnings)
        lines.append("")

    lines.extend(
        [
            "## 证据溯源表",
            "",
            "| 编号 | 来源模块 | 指标 | 数值 | 说明 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for ev in evidence:
        lines.append(
            f"| {ev.evidence_id} | {ev.source_module} | {ev.metric} | {ev.value} | {ev.note} |"
        )
    lines.extend(["", f"> {_DISCLAIMER}"])
    return "\n".join(lines)


def generate_multi_agent_research_report(
    connection: duckdb.DuckDBPyConnection,
    *,
    instrument_id: str,
    trade_date: date,
    asof: datetime,
    benchmark_index_id: str | None = "000300.SH",
    lookback_sessions: int = 120,
    source: str | None = None,
    fundamental_source: str | None = None,
) -> MultiAgentResearchReport:
    """Run deterministic specialist analysts, debate, risk review, and evidence audit."""
    normalized_id = instrument_id.strip().upper()
    if not normalized_id:
        raise ValueError("instrument_id cannot be empty")
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone offset")
    if not 20 <= lookback_sessions <= 250:
        raise ValueError("lookback_sessions must be between 20 and 250")

    asof_utc = asof.astimezone(UTC)
    asof_iso = asof_utc.isoformat()
    bench_id = (
        benchmark_index_id.strip().upper()
        if benchmark_index_id and benchmark_index_id.strip()
        else None
    )

    evidence: list[ResearchEvidence] = []
    counter = [0]
    warnings: list[str] = []
    bull_thesis: list[str] = []
    bear_thesis: list[str] = []
    bull_ev: list[str] = []
    bear_ev: list[str] = []
    risk_flags: list[str] = []
    blocking_issues: list[str] = []
    risk_ev: list[str] = []

    ta = calculate_technical_analysis(
        connection,
        normalized_id,
        trade_date,
        asof=asof_utc,
        lookback_sessions=lookback_sessions,
        benchmark_index_id=bench_id,
        source=source,
    )
    warnings.extend(ta.warnings)
    overview = calculate_indices_overview(connection, trade_date, asof=asof_utc)
    sentiment = calculate_sentiment_trend(
        connection, trade_date, asof=asof_utc, lookback_sessions=20
    )

    score_total = 0

    # 1. Market analyst
    m_ev: list[str] = []
    m_points: list[str] = []
    e_idx = _add_ev(
        evidence,
        counter,
        source_module="market_sentiment.indices_overview",
        metric="多指数趋势分布",
        value=f"多头{overview.bullish_count}/震荡{overview.mixed_count}/空头{overview.bearish_count}",
        asof_iso=asof_iso,
    )
    m_ev.append(e_idx)
    e_style = _add_ev(
        evidence,
        counter,
        source_module="market_sentiment.style_divergence",
        metric="大小盘风格倾向",
        value=overview.style_divergence.style_bias,
        asof_iso=asof_iso,
        note=(
            f"5日成长-大盘: {overview.style_divergence.growth_vs_large_5d_pct}%"
            if overview.style_divergence.growth_vs_large_5d_pct is not None
            else "缺少对照指数收益"
        ),
    )
    m_ev.append(e_style)
    if sentiment.sessions_count > 0:
        e_sent = _add_ev(
            evidence,
            counter,
            source_module="market_sentiment.trend",
            metric="近20日市场广度",
            value=(
                f"偏强日{sentiment.strong_breadth_sessions}/偏弱日{sentiment.weak_breadth_sessions}"
                f"/最新上涨占比{sentiment.latest_advance_ratio_pct}%"
            ),
            asof_iso=asof_iso,
        )
        m_ev.append(e_sent)
        m_points.append(
            f"近 {sentiment.sessions_count} 交易日偏强日 {sentiment.strong_breadth_sessions} 天、"
            f"偏弱日 {sentiment.weak_breadth_sessions} 天。"
        )
    if overview.bullish_count >= 3:
        m_stance = "bullish"
        m_summary = "主要宽基指数多数处于均线上方，大盘环境偏暖。"
        score_total += 15
        bull_thesis.append("宽基指数多数处于多头结构，市场环境提供顺风。")
        bull_ev.append(e_idx)
    elif overview.bearish_count >= 3:
        m_stance = "bearish"
        m_summary = "主要宽基指数多数处于均线下方，系统性风险偏高。"
        score_total -= 15
        bear_thesis.append("宽基指数普遍承压于均线下方，贝塔环境偏弱。")
        bear_ev.append(e_idx)
        risk_flags.append("broad_market_bearish_regime")
        risk_ev.append(e_idx)
    elif overview.unavailable_count == len(overview.items):
        m_stance = "insufficient_data"
        m_summary = "本地指数日线不足，无法判断大盘环境。"
    else:
        m_stance = "neutral"
        m_summary = "宽基指数呈分化震荡格局。"
    m_points.append(f"风格倾向：{overview.style_divergence.style_bias}。")
    market_op = AgentOpinion(
        role_id="market_analyst",
        role_name="市场环境分析师",
        stance=m_stance,
        confidence="medium" if overview.unavailable_count == 0 else "low",
        summary=m_summary,
        key_points=tuple(m_points),
        evidence_ids=tuple(m_ev),
    )

    # 2. Technical analyst
    t_ev: list[str] = []
    t_points: list[str] = []
    if ta.latest is None:
        t_stance = "insufficient_data"
        t_conf = "low"
        t_summary = "本地暂无该标的在指定截止时间内的可用日线数据。"
        blocking_issues.append("no_stock_daily_bars_available")
    else:
        latest = ta.latest
        e_price = _add_ev(
            evidence,
            counter,
            source_module="technical_analysis.latest",
            metric="最新收盘与涨跌",
            value=f"{latest.close:.2f}（日涨跌 {latest.change_pct}%）",
            asof_iso=asof_iso,
            note=f"交易日 {latest.trade_date.isoformat()}，样本 {ta.observed_bars} 根",
        )
        t_ev.append(e_price)
        e_osc = _add_ev(
            evidence,
            counter,
            source_module="technical_analysis.oscillators",
            metric="RSI14 / MACD DIF / KDJ K",
            value=f"RSI={latest.rsi14}, DIF={latest.macd_dif}, K={latest.kdj_k}",
            asof_iso=asof_iso,
        )
        t_ev.append(e_osc)
        e_vol = _add_ev(
            evidence,
            counter,
            source_module="technical_analysis.volume_risk",
            metric="量比20 / ATR14%",
            value=f"量比={latest.volume_ratio_20}, ATR14%={latest.atr14_pct}%",
            asof_iso=asof_iso,
        )
        t_ev.append(e_vol)
        bull_sigs = [s for s in ta.signals if s.direction == "bullish"]
        bear_sigs = [s for s in ta.signals if s.direction == "bearish"]
        if ta.signals:
            e_sig = _add_ev(
                evidence,
                counter,
                source_module="technical_analysis.signals",
                metric="确定性形态信号",
                value="、".join(s.name for s in ta.signals),
                asof_iso=asof_iso,
            )
            t_ev.append(e_sig)
            for s in bull_sigs:
                bull_thesis.append(f"技术信号触发：{s.name}")
                bull_ev.append(e_sig)
            for s in bear_sigs:
                bear_thesis.append(f"技术信号预警：{s.name}")
                bear_ev.append(e_sig)
        t_points.append(
            f"样本 {ta.observed_bars} 根（{ta.data_quality}），"
            f"命中多头信号 {len(bull_sigs)} 项、空头信号 {len(bear_sigs)} 项。"
        )
        if ta.support_levels:
            sup_str = ", ".join(f"{lv.price:.2f}" for lv in ta.support_levels)
            t_points.append(f"下方参考支撑：{sup_str}")
        if ta.resistance_levels:
            res_str = ", ".join(f"{lv.price:.2f}" for lv in ta.resistance_levels)
            t_points.append(f"上方参考压力：{res_str}")

        delta_sig = len(bull_sigs) - len(bear_sigs)
        score_total += max(-35, min(35, delta_sig * 10))
        if latest.ma20 is not None and latest.close > latest.ma20:
            score_total += 10
        elif latest.ma20 is not None and latest.close < latest.ma20:
            score_total -= 10
        if delta_sig >= 2:
            t_stance = "bullish"
            t_summary = "技术面偏强，多头结构与形态信号占优。"
        elif delta_sig <= -2:
            t_stance = "bearish"
            t_summary = "技术面偏弱，空头信号占优。"
        else:
            t_stance = "neutral"
            t_summary = "技术面多空信号交织，处于均衡或蓄势阶段。"
        t_conf = "high" if ta.data_quality == "ready" else "medium"

        if latest.atr14_pct is not None and latest.atr14_pct >= 8.0:
            risk_flags.append("high_atr14_volatility")
            risk_ev.append(e_vol)
        elif latest.atr14_pct is not None and latest.atr14_pct >= 5.0:
            risk_flags.append("elevated_atr14_volatility")
            risk_ev.append(e_vol)
        if latest.rsi14 is not None and latest.rsi14 >= 75.0:
            risk_flags.append("rsi_overbought_risk")
            risk_ev.append(e_osc)
        if ta.data_quality != "ready":
            risk_flags.append(f"data_quality_{ta.data_quality}")
            risk_ev.append(e_price)
        if ta.ambiguous_keys > 0:
            risk_flags.append(f"ambiguous_bar_versions:{ta.ambiguous_keys}")
            risk_ev.append(e_price)

    tech_op = AgentOpinion(
        role_id="technical_analyst",
        role_name="技术分析师",
        stance=t_stance,
        confidence=t_conf,
        summary=t_summary,
        key_points=tuple(t_points),
        evidence_ids=tuple(t_ev),
    )

    # 3. Relative strength analyst
    rs = ta.relative_strength
    rs_ev: list[str] = []
    rs_points: list[str] = []
    if rs.available and rs.rs_20d_pct is not None:
        e_rs = _add_ev(
            evidence,
            counter,
            source_module="technical_analysis.relative_strength",
            metric=f"相对基准强弱({rs.benchmark_index_id})",
            value=f"RS5日={rs.rs_5d_pct}%, RS20日={rs.rs_20d_pct}%",
            asof_iso=asof_iso,
            note=f"对齐 {rs.aligned_sessions} 个交易日",
        )
        rs_ev.append(e_rs)
        rs_points.append(f"对齐 {rs.aligned_sessions} 个交易日，RS20日为 {rs.rs_20d_pct}%。")
        if rs.rs_20d_pct >= 3.0:
            rs_stance = "bullish"
            rs_summary = f"近 20 日显著跑赢基准 {rs.benchmark_index_id}，具备相对强势特征。"
            score_total += 15
            bull_thesis.append(f"相对 {rs.benchmark_index_id} 20 日超额强弱为 +{rs.rs_20d_pct}%。")
            bull_ev.append(e_rs)
        elif rs.rs_20d_pct <= -3.0:
            rs_stance = "bearish"
            rs_summary = f"近 20 日明显跑输基准 {rs.benchmark_index_id}，相对弱势。"
            score_total -= 15
            bear_thesis.append(f"相对 {rs.benchmark_index_id} 20 日超额强弱为 {rs.rs_20d_pct}%。")
            bear_ev.append(e_rs)
        else:
            rs_stance = "neutral"
            rs_summary = f"与基准 {rs.benchmark_index_id} 表现基本同步。"
        rs_conf = "medium"
    else:
        rs_stance = "insufficient_data"
        rs_conf = "low"
        rs_summary = f"相对强弱数据不足（{rs.unavailable_reason or '未知原因'}）。"
    rs_op = AgentOpinion(
        role_id="relative_strength_analyst",
        role_name="相对强弱研究员",
        stance=rs_stance,
        confidence=rs_conf,
        summary=rs_summary,
        key_points=tuple(rs_points),
        evidence_ids=tuple(rs_ev),
    )

    # 4. Fundamental analyst
    f_ev: list[str] = []
    f_points: list[str] = []
    f_source = (
        fundamental_source.strip()
        if fundamental_source and fundamental_source.strip()
        else None
    )
    if f_source is None:
        f_stance = "insufficient_data"
        f_conf = "low"
        f_summary = "未指定财报数据源（fundamental_source），本报告未纳入财务基本面结论。"
        f_points.append("为避免无依据编造，缺失财报时仅标记为数据不足。")
    else:
        history = query_financial_reports_asof(
            connection,
            source=f_source,
            asof=asof_utc,
            instrument_id=normalized_id,
            limit=2_000,
        )
        snap = build_fundamental_snapshot(
            list(history.items),
            instrument_id=normalized_id,
            source=f_source,
            asof=asof_utc,
        )
        if snap.report_count == 0:
            f_stance = "insufficient_data"
            f_conf = "low"
            f_summary = f"数据源 {f_source} 下暂无截止时点内的财报记录。"
        else:
            e_fun = _add_ev(
                evidence,
                counter,
                source_module="fundamental_analysis.snapshot",
                metric="TTM 业绩与财务质量",
                value=(
                    f"营收={snap.revenue_ttm}, 归母净利={snap.parent_net_profit_ttm}, "
                    f"负债率={snap.debt_to_asset_pct}%, ROE={snap.roe_pct}%"
                ),
                asof_iso=asof_iso,
                note=f"最新期 {snap.latest_income_period}，画像 {snap.quality_profile}",
            )
            f_ev.append(e_fun)
            f_points.append(f"诊断画像：{snap.quality_profile}（共 {snap.report_count} 份报告）。")
            if snap.quality_flags:
                f_stance = "cautious"
                f_summary = "财报触发规则风险关注项，建议审慎核验现金流与盈利质量。"
                score_total -= 10
                bear_thesis.append(f"基本面触发风险提示：{', '.join(snap.quality_flags)}。")
                bear_ev.append(e_fun)
                risk_flags.append("fundamental_quality_flags")
                risk_ev.append(e_fun)
            else:
                f_stance = "bullish"
                f_summary = "当前可用财报未触发预设财务风险规则。"
                score_total += 10
                bull_thesis.append("财报质量画像未触发规则风险提示。")
                bull_ev.append(e_fun)
            f_conf = "medium"
    fund_op = AgentOpinion(
        role_id="fundamental_analyst",
        role_name="基本面与财务分析师",
        stance=f_stance,
        confidence=f_conf,
        summary=f_summary,
        key_points=tuple(f_points),
        evidence_ids=tuple(f_ev),
    )

    analysts = (market_op, tech_op, rs_op, fund_op)

    # 5. Risk officer
    if _is_st_name(ta.instrument_name):
        risk_flags.append("special_treatment_name")
    if blocking_issues or len(risk_flags) >= 3:
        risk_level = "high"
        position_guidance = "当前存在高风险或数据阻断项，仅建议保持观察并补齐数据。"
    elif len(risk_flags) == 2:
        risk_level = "elevated"
        position_guidance = "风险因子偏多，研究视角建议控制单一标的暴露上限。"
    elif len(risk_flags) == 1:
        risk_level = "medium"
        position_guidance = "存在单项风险提示，建议结合止损与市场阶段综合评估。"
    else:
        risk_level = "low"
        position_guidance = "未触发显著规则风险提示，仍须独立验证估值与流动性。"

    risk_review = RiskReview(
        risk_level=risk_level,
        risk_flags=tuple(dict.fromkeys(risk_flags)),
        position_guidance=position_guidance,
        blocking_issues=tuple(blocking_issues),
        evidence_ids=tuple(dict.fromkeys(risk_ev)),
    )

    # 6. Debate summary
    if len(bull_thesis) > len(bear_thesis):
        balance = f"多头论据（{len(bull_thesis)} 项）多于空头论据（{len(bear_thesis)} 项）。"
    elif len(bear_thesis) > len(bull_thesis):
        balance = f"空头论据（{len(bear_thesis)} 项）多于多头论据（{len(bull_thesis)} 项）。"
    else:
        balance = f"多空论据数量均衡（各 {len(bull_thesis)} 项）。"
    debate = DebateRound(
        bull_thesis=tuple(bull_thesis),
        bear_thesis=tuple(bear_thesis),
        bull_evidence_ids=tuple(dict.fromkeys(bull_ev)),
        bear_evidence_ids=tuple(dict.fromkeys(bear_ev)),
        balance_assessment=balance,
    )

    # 7. Final synthesis
    conviction = max(-100, min(100, score_total))
    if ta.latest is None:
        overall_stance = "insufficient_data"
        exec_summary = f"{normalized_id} 缺少本地可用日线数据，无法形成有效投研判断。"
    elif conviction >= 30:
        overall_stance = "constructive"
        exec_summary = (
            f"综合 4 位分析师观点与风险审查，{ta.instrument_name or normalized_id} "
            f"确定性评分为 {conviction}，当前偏向积极研究跟踪（风险等级：{risk_level}）。"
        )
    elif conviction <= -30:
        overall_stance = "defensive"
        exec_summary = (
            f"综合 4 位分析师观点与风险审查，{ta.instrument_name or normalized_id} "
            f"确定性评分为 {conviction}，当前偏向防御观望（风险等级：{risk_level}）。"
        )
    else:
        overall_stance = "neutral_watch"
        exec_summary = (
            f"综合 4 位分析师观点与风险审查，{ta.instrument_name or normalized_id} "
            f"确定性评分为 {conviction}，当前建议中性跟踪等待更明确共振（风险等级：{risk_level}）。"
        )

    # 8. Deterministic evidence audit
    known_ids = {item.evidence_id for item in evidence}
    cited: list[str] = []
    for op in analysts:
        cited.extend(op.evidence_ids)
    cited.extend(debate.bull_evidence_ids)
    cited.extend(debate.bear_evidence_ids)
    cited.extend(risk_review.evidence_ids)
    cited_set = set(cited)
    dangling = tuple(sorted(cited_set - known_ids))
    audit = EvidenceAudit(
        passed=len(dangling) == 0,
        total_evidence_items=len(evidence),
        cited_evidence_ids=len(cited_set),
        dangling_citations=dangling,
        numeric_integrity="verified_deterministic_source",
    )

    report_id = hashlib.sha256(
        f"{normalized_id}|{trade_date.isoformat()}|{asof_iso}|{bench_id}|{f_source}".encode()
    ).hexdigest()[:16]

    markdown = _render_markdown(
        report_id=report_id,
        instrument_id=normalized_id,
        instrument_name=ta.instrument_name,
        trade_date=trade_date,
        asof_iso=asof_iso,
        benchmark_index_id=bench_id,
        overall_stance=overall_stance,
        conviction_score=conviction,
        executive_summary=exec_summary,
        analysts=analysts,
        debate=debate,
        risk_review=risk_review,
        evidence=tuple(evidence),
        audit=audit,
        warnings=tuple(dict.fromkeys(warnings)),
    )

    return MultiAgentResearchReport(
        report_id=report_id,
        instrument_id=normalized_id,
        instrument_name=ta.instrument_name,
        trade_date=trade_date,
        asof=asof_utc,
        benchmark_index_id=bench_id,
        mode="deterministic_local",
        overall_stance=overall_stance,
        conviction_score=conviction,
        executive_summary=exec_summary,
        analyst_opinions=analysts,
        debate=debate,
        risk_review=risk_review,
        evidence=tuple(evidence),
        audit=audit,
        markdown_report=markdown,
        warnings=tuple(dict.fromkeys(warnings)),
    )
