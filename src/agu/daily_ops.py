"""Daily automated research report generation, storage, and listing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

from agu.config import Settings
from agu.market_scanner import MarketScanRequest, run_market_scan
from agu.market_sentiment import calculate_indices_overview, calculate_sentiment_trend
from agu.research_agents import generate_multi_agent_research_report
from agu.storage import inspect_storage, open_database_with_retry

_REPORT_FILENAME_RE = re.compile(r"^daily_report_\d{4}-\d{2}-\d{2}\.md$")


@dataclass(frozen=True, slots=True)
class DailyOpsReportFile:
    filename: str
    trade_date: str
    size_bytes: int
    modified_at: datetime


@dataclass(frozen=True, slots=True)
class DailyOpsReportSummary:
    trade_date: date
    asof: datetime
    markdown_filename: str
    json_filename: str
    markdown_path: str
    json_path: str
    scanned_count: int
    top_instruments: tuple[str, ...]
    free_disk_gb: float
    markdown_content: str


def _reports_dir(settings: Settings):
    return (settings.data_dir / "reports").resolve()


def generate_daily_ops_report(
    settings: Settings,
    *,
    trade_date: date,
    asof: datetime,
    top_n: int = 3,
    benchmark_index_id: str | None = "000300.SH",
    connection=None,
) -> DailyOpsReportSummary:
    """Generate a daily market overview, scan shortlist, and top-N agent briefs."""
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone offset")
    if not 1 <= top_n <= 10:
        raise ValueError("top_n must be between 1 and 10")

    asof_utc = asof.astimezone(UTC)
    storage_plan = inspect_storage(settings)
    free_gb = round(storage_plan.free_disk_bytes / 1024**3, 2)

    owns_conn = connection is None
    conn = (
        open_database_with_retry(settings, read_only=True)
        if owns_conn
        else connection
    )
    try:
        overview = calculate_indices_overview(conn, trade_date, asof=asof_utc)
        sentiment = calculate_sentiment_trend(
            conn, trade_date, asof=asof_utc, lookback_sessions=20
        )
        scan = run_market_scan(
            conn,
            MarketScanRequest(
                trade_date=trade_date,
                asof=asof_utc,
                benchmark_index_id=benchmark_index_id,
                sort_by="score",
                limit=max(top_n, 10),
                min_bars=1,
            ),
        )
        top_reports = [
            generate_multi_agent_research_report(
                conn,
                instrument_id=item.instrument_id,
                trade_date=trade_date,
                asof=asof_utc,
                benchmark_index_id=benchmark_index_id,
            )
            for item in scan.items[:top_n]
        ]
    finally:
        if owns_conn:
            conn.close()

    date_str = trade_date.isoformat()
    md_name = f"daily_report_{date_str}.md"
    json_name = f"daily_report_{date_str}.json"
    out_dir = _reports_dir(settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / md_name
    json_path = out_dir / json_name

    lines = [
        f"# Agu 每日自动投研日报（{date_str}）",
        "",
        f"- 生成时间（UTC）：`{datetime.now(UTC).isoformat()}`",
        f"- 数据截止（asof）：`{asof_utc.isoformat()}`",
        f"- 数据目录剩余空间：`{free_gb:.2f} GB`",
        f"- 相对强弱基准：`{benchmark_index_id or '无'}`",
        "",
        "## 一、大盘指数与风格分化",
        "",
        f"- 多头 / 震荡 / 空头 / 缺失：`{overview.bullish_count}` / "
        f"`{overview.mixed_count}` / `{overview.bearish_count}` / `{overview.unavailable_count}`",
        f"- 大小盘风格倾向：`{overview.style_divergence.style_bias}`"
        f"（5日成长-大盘：`{overview.style_divergence.growth_vs_large_5d_pct}%`）",
        "",
        "| 指数代码 | 最新收盘 | 5日涨跌% | 20日涨跌% | 趋势状态 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in overview.items:
        r5 = "—" if item.return_5d_pct is None else f"{item.return_5d_pct:.2f}%"
        r20 = "—" if item.return_20d_pct is None else f"{item.return_20d_pct:.2f}%"
        cl = "—" if item.latest_close is None else f"{item.latest_close:.2f}"
        lines.append(f"| {item.index_id} | {cl} | {r5} | {r20} | {item.trend_signal} |")

    lines.extend(
        [
            "",
            "## 二、市场情绪趋势（近 20 交易日）",
            "",
            f"- 有效交易日：`{sentiment.sessions_count}`",
            f"- 偏强日（≥60%）：`{sentiment.strong_breadth_sessions}` / "
            f"偏弱日（≤40%）：`{sentiment.weak_breadth_sessions}`",
            f"- 最新上涨占比：`{sentiment.latest_advance_ratio_pct}%`",
            f"- 最新净强势（±5%）：`{sentiment.latest_net_strong_count}`",
            "",
            f"## 三、全市场扫描 Top {len(scan.items)}（共扫描 {scan.total_scanned} 只）",
            "",
            "| 排名 | 代码 | 名称 | 评分 | 收盘 | 20日% | RS20日% | 信号 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for idx, item in enumerate(scan.items, start=1):
        r20 = "—" if item.return_20d_pct is None else f"{item.return_20d_pct:.2f}%"
        rs20 = "—" if item.rs_20d_pct is None else f"{item.rs_20d_pct:.2f}%"
        sigs = " / ".join(item.signals[:3]) if item.signals else "—"
        lines.append(
            f"| {idx} | {item.instrument_id} | {item.name} | {item.score} | "
            f"{item.close:.2f} | {r20} | {rs20} | {sigs} |"
        )

    lines.extend(["", f"## 四、重点标的 AI 多智能体摘要（Top {len(top_reports)}）", ""])
    for rep in top_reports:
        lines.append(
            f"### {rep.instrument_name or rep.instrument_id}（{rep.instrument_id}）"
            f" · 立场 `{rep.overall_stance}` · 评分 `{rep.conviction_score}`"
        )
        lines.append("")
        lines.append(rep.executive_summary)
        lines.append(
            f"- 证据核验：`{'通过' if rep.audit.passed else '未通过'}`"
            f"（{rep.audit.cited_evidence_ids}/{rep.audit.total_evidence_items}）"
        )
        lines.append("")

    lines.extend(
        [
            "---",
            "本报告由本地确定性研究引擎自动生成，仅用于研究辅助，不构成投资建议。",
        ]
    )
    md_content = "\n".join(lines)
    md_path.write_text(md_content, encoding="utf-8")

    summary_payload = {
        "trade_date": date_str,
        "asof": asof_utc.isoformat(),
        "free_disk_gb": free_gb,
        "scanned_count": scan.total_scanned,
        "top_instruments": [rep.instrument_id for rep in top_reports],
        "bullish_indices": overview.bullish_count,
        "bearish_indices": overview.bearish_count,
        "style_bias": overview.style_divergence.style_bias,
        "latest_advance_ratio_pct": sentiment.latest_advance_ratio_pct,
        "markdown_filename": md_name,
    }
    json_path.write_text(
        json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return DailyOpsReportSummary(
        trade_date=trade_date,
        asof=asof_utc,
        markdown_filename=md_name,
        json_filename=json_name,
        markdown_path=str(md_path),
        json_path=str(json_path),
        scanned_count=scan.total_scanned,
        top_instruments=tuple(rep.instrument_id for rep in top_reports),
        free_disk_gb=free_gb,
        markdown_content=md_content,
    )


def list_daily_ops_reports(
    settings: Settings, *, limit: int = 30
) -> tuple[DailyOpsReportFile, ...]:
    out_dir = _reports_dir(settings)
    if not out_dir.is_dir():
        return ()
    files: list[DailyOpsReportFile] = []
    for path in out_dir.iterdir():
        if not path.is_file() or not _REPORT_FILENAME_RE.match(path.name):
            continue
        stat = path.stat()
        t_date = path.name.removeprefix("daily_report_").removesuffix(".md")
        files.append(
            DailyOpsReportFile(
                filename=path.name,
                trade_date=t_date,
                size_bytes=stat.st_size,
                modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            )
        )
    files.sort(key=lambda item: item.filename, reverse=True)
    return tuple(files[:limit])


def read_daily_ops_report(settings: Settings, filename: str) -> str:
    clean = filename.strip()
    if not _REPORT_FILENAME_RE.match(clean):
        raise ValueError("invalid daily report filename")
    out_dir = _reports_dir(settings)
    target = (out_dir / clean).resolve()
    if not target.is_relative_to(out_dir) or not target.is_file():
        raise FileNotFoundError(f"daily report not found: {clean}")
    return target.read_text(encoding="utf-8")
