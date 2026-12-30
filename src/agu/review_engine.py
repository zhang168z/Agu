"""Beginner-friendly A-share daily review engine (DuckDB SQL, no pandas)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

NOISE_CONCEPTS = frozenset(
    {
        "融资融券",
        "沪股通",
        "深股通",
        "MSCI中国",
        "昨日涨停",
        "昨日涨停_含一字",
        "昨日连板",
        "昨日连板_含一字",
        "昨日触板",
        "转债标的",
        "机构重仓",
        "基金重仓",
        "QFII重仓",
        "社保重仓",
        "北向重仓",
        "标准普尔",
        "富时罗素",
        "中证500",
        "沪深300_",
        "上证180_",
        "上证380",
        "深证100R",
        "创蓝筹",
        "百元股",
        "破净股",
        "高价股",
        "低价股",
        "微盘股",
        "ST股",
        "HS300_",
        "AH股",
        "AB股",
        "含H股",
        "含B股",
        "B股",
        "送转预期",
        "高送转",
        "预盈预增",
        "预亏预减",
        "证金持股",
        "央国企改革",
        "国企改革",
        "股权激励",
        "回购增持再贷款概念",
    }
)


class ReviewDataIncompleteError(RuntimeError):
    """Raised when market coverage or concept data is insufficient for review."""


@dataclass(frozen=True, slots=True)
class StockFeature:
    trade_date: date
    instrument_id: str
    name: str
    exchange: str
    board: str | None
    security_status: str | None
    open_price: float
    high: float
    low: float
    close: float
    prev_close: float | None
    volume: int
    turnover: float
    pct_change: float | None
    ma5: float | None
    ma10: float | None
    ma20: float | None
    high_20d: float | None
    ret_5d: float | None
    turnover_ma5: float | None
    upper_limit: float | None
    lower_limit: float | None
    limit_state: str  # limit_up | one_word_up | touched_up | limit_down | normal | unknown
    streak: int | None
    float_mv: float | None  # 100M yuan (亿)


_FEATURES_SQL = """
WITH cls AS (
    SELECT
        b.instrument_id,
        b.trade_date,
        c.board,
        c.security_status
    FROM daily_bars b
    LEFT JOIN instrument_classifications c
      ON c.instrument_id = b.instrument_id
     AND c.effective_from <= b.trade_date
     AND (c.effective_to IS NULL OR b.trade_date <= c.effective_to)
    WHERE b.trade_date BETWEEN ? AND ?
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY b.instrument_id, b.trade_date
        ORDER BY c.effective_from DESC NULLS LAST, c.source_asof DESC NULLS LAST
    ) = 1
),
joined_bars AS (
    SELECT
        b.trade_date,
        b.instrument_id,
        m.name,
        m.exchange,
        cls.board,
        cls.security_status,
        CAST(b.open AS DOUBLE) AS open_price,
        CAST(b.high AS DOUBLE) AS high,
        CAST(b.low AS DOUBLE) AS low,
        CAST(b.close AS DOUBLE) AS close,
        CAST(b.volume AS BIGINT) AS volume,
        COALESCE(CAST(b.turnover AS DOUBLE), 0.0) AS turnover,
        CAST(r.limit_pct AS DOUBLE) AS limit_pct,
        CASE
            WHEN snap.snap_float_mv IS NOT NULL AND snap.snap_close > 0
            THEN CAST(snap.snap_float_mv AS DOUBLE)
                 * (CAST(b.close AS DOUBLE) / CAST(snap.snap_close AS DOUBLE))
            ELSE NULL
        END AS float_mv
    FROM daily_bars b
    JOIN instrument_master m ON m.instrument_id = b.instrument_id
    LEFT JOIN cls ON cls.instrument_id = b.instrument_id AND cls.trade_date = b.trade_date
    LEFT JOIN price_limit_rules r
      ON r.exchange = m.exchange
     AND r.board = cls.board
     AND r.security_status = cls.security_status
     AND r.effective_from <= b.trade_date
     AND (r.effective_to IS NULL OR b.trade_date <= r.effective_to)
    LEFT JOIN (
        SELECT s.instrument_id, s.trade_date AS snap_date, s.float_mv AS snap_float_mv,
               sb.close AS snap_close
        FROM review_stock_snapshots s
        JOIN daily_bars sb
          ON sb.instrument_id = s.instrument_id AND sb.trade_date = s.trade_date
    ) snap
      ON snap.instrument_id = b.instrument_id AND snap.snap_date <= b.trade_date
    WHERE b.trade_date BETWEEN ? AND ?
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY b.instrument_id, b.trade_date
        ORDER BY snap.snap_date DESC NULLS LAST,
                 r.effective_from DESC NULLS LAST,
                 r.source_asof DESC NULLS LAST
    ) = 1
),
raw_bars AS (
    SELECT
        *,
        LAG(close) OVER w AS prev_close,
        AVG(close) OVER (w ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) AS ma5,
        COUNT(close) OVER (w ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) AS cnt5,
        AVG(close) OVER (w ROWS BETWEEN 9 PRECEDING AND CURRENT ROW) AS ma10,
        COUNT(close) OVER (w ROWS BETWEEN 9 PRECEDING AND CURRENT ROW) AS cnt10,
        AVG(close) OVER (w ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS ma20,
        COUNT(close) OVER (w ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS cnt20,
        MAX(high) OVER (w ROWS BETWEEN 20 PRECEDING AND 1 PRECEDING) AS high_20d,
        LAG(close, 5) OVER w AS close_5d_ago,
        AVG(turnover) OVER (w ROWS BETWEEN 5 PRECEDING AND 1 PRECEDING) AS turnover_ma5
    FROM joined_bars
    WINDOW w AS (PARTITION BY instrument_id ORDER BY trade_date)
),
with_limits AS (
    SELECT
        *,
        CASE
            WHEN prev_close > 0 THEN (close / prev_close - 1.0) * 100.0
            ELSE NULL
        END AS pct_change,
        CASE
            WHEN prev_close > 0 AND limit_pct IS NOT NULL
            THEN ROUND(prev_close * (1.0 + limit_pct), 2)
            ELSE NULL
        END AS upper_limit,
        CASE
            WHEN prev_close > 0 AND limit_pct IS NOT NULL
            THEN ROUND(prev_close * (1.0 - limit_pct), 2)
            ELSE NULL
        END AS lower_limit
    FROM raw_bars
),
with_state AS (
    SELECT
        *,
        CASE
            WHEN prev_close IS NULL OR upper_limit IS NULL THEN 'unknown'
            WHEN close = upper_limit
                 AND open_price = high AND high = low AND low = close THEN 'one_word_up'
            WHEN close = upper_limit THEN 'limit_up'
            WHEN high >= upper_limit THEN 'touched_up'
            WHEN close = lower_limit THEN 'limit_down'
            ELSE 'normal'
        END AS limit_state
    FROM with_limits
),
with_grp AS (
    SELECT
        *,
        SUM(CASE WHEN limit_state IN ('limit_up', 'one_word_up') THEN 0 ELSE 1 END)
            OVER (PARTITION BY instrument_id ORDER BY trade_date) AS break_grp
    FROM with_state
)
SELECT
    trade_date,
    instrument_id,
    name,
    exchange,
    board,
    security_status,
    open_price,
    high,
    low,
    close,
    prev_close,
    volume,
    turnover,
    pct_change,
    CASE WHEN cnt5 = 5 THEN ma5 ELSE NULL END AS ma5,
    CASE WHEN cnt10 = 10 THEN ma10 ELSE NULL END AS ma10,
    CASE WHEN cnt20 = 20 THEN ma20 ELSE NULL END AS ma20,
    high_20d,
    CASE WHEN close_5d_ago > 0 THEN (close / close_5d_ago - 1.0) * 100.0 ELSE NULL END AS ret_5d,
    turnover_ma5,
    upper_limit,
    lower_limit,
    limit_state,
    CASE
        WHEN limit_state = 'unknown' THEN NULL
        WHEN limit_state IN ('limit_up', 'one_word_up') THEN
            CASE
                WHEN MAX(CASE WHEN limit_state = 'unknown' THEN trade_date ELSE NULL END)
                    OVER (PARTITION BY instrument_id, break_grp) IS NOT NULL THEN NULL
                ELSE SUM(CASE WHEN limit_state IN ('limit_up', 'one_word_up') THEN 1 ELSE 0 END)
                    OVER (PARTITION BY instrument_id, break_grp ORDER BY trade_date)
            END
        ELSE 0
    END AS streak,
    float_mv
FROM with_grp
WHERE trade_date BETWEEN ? AND ?
ORDER BY trade_date, instrument_id
"""


def load_features(
    connection: duckdb.DuckDBPyConnection,
    start_date: date,
    end_date: date,
    *,
    warmup_days: int = 60,
) -> list[StockFeature]:
    """Load daily stock features with rolling MAs, limit state, and streak via DuckDB SQL."""
    from datetime import timedelta

    load_start = start_date - timedelta(days=warmup_days)
    rows = connection.execute(
        _FEATURES_SQL,
        [load_start, end_date, load_start, end_date, start_date, end_date],
    ).fetchall()
    return [
        StockFeature(
            trade_date=r[0],
            instrument_id=r[1],
            name=r[2],
            exchange=r[3],
            board=r[4],
            security_status=r[5],
            open_price=float(r[6]),
            high=float(r[7]),
            low=float(r[8]),
            close=float(r[9]),
            prev_close=float(r[10]) if r[10] is not None else None,
            volume=int(r[11]),
            turnover=float(r[12]),
            pct_change=float(r[13]) if r[13] is not None else None,
            ma5=float(r[14]) if r[14] is not None else None,
            ma10=float(r[15]) if r[15] is not None else None,
            ma20=float(r[16]) if r[16] is not None else None,
            high_20d=float(r[17]) if r[17] is not None else None,
            ret_5d=float(r[18]) if r[18] is not None else None,
            turnover_ma5=float(r[19]) if r[19] is not None else None,
            upper_limit=float(r[20]) if r[20] is not None else None,
            lower_limit=float(r[21]) if r[21] is not None else None,
            limit_state=str(r[22]),
            streak=int(r[23]) if r[23] is not None else None,
            float_mv=float(r[24]) if r[24] is not None else None,
        )
        for r in rows
    ]


def _percentile_ranks(values: dict[str, float]) -> dict[str, float]:
    if not values:
        return {}
    if len(values) == 1:
        only = next(iter(values))
        return {only: 1.0}
    ordered = sorted(values.items(), key=lambda item: item[1])
    n = len(ordered)
    ranks: dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0
        pct = avg_rank / (n - 1)
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = pct
        i = j + 1
    return ranks


def load_concept_memberships(
    connection: duckdb.DuckDBPyConnection,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Return (sector_id -> sector_name, sector_id -> list[instrument_id]) excluding noise."""
    rows = connection.execute(
        """
        SELECT sm.sector_id, sm.sector_name, mem.instrument_id
        FROM sector_master sm
        JOIN sector_membership mem ON mem.sector_id = sm.sector_id
        WHERE sm.sector_type = 'concept' AND mem.effective_to IS NULL
        """
    ).fetchall()
    names: dict[str, str] = {}
    members: dict[str, list[str]] = defaultdict(list)
    for sec_id, sec_name, inst_id in rows:
        clean_name = str(sec_name).strip()
        if clean_name in NOISE_CONCEPTS:
            continue
        names[sec_id] = clean_name
        members[sec_id].append(inst_id)
    return names, {k: list(dict.fromkeys(v)) for k, v in members.items()}


def load_sector_daily_pct(
    connection: duckdb.DuckDBPyConnection,
    start_date: date,
    end_date: date,
) -> dict[tuple[date, str], float]:
    from datetime import timedelta

    rows = connection.execute(
        """
        WITH s AS (
            SELECT
                sector_id,
                trade_date,
                CAST(close AS DOUBLE) AS close,
                LAG(CAST(close AS DOUBLE)) OVER (
                    PARTITION BY sector_id ORDER BY trade_date
                ) AS prev_close
            FROM sector_daily_bars
            WHERE trade_date BETWEEN ? AND ?
        )
        SELECT trade_date, sector_id, (close / prev_close - 1.0) * 100.0
        FROM s
        WHERE trade_date BETWEEN ? AND ? AND prev_close > 0
        """,
        [start_date - timedelta(days=20), end_date, start_date, end_date],
    ).fetchall()
    return {(r[0], r[1]): float(r[2]) for r in rows}


def score_themes_on_window(
    window_dates: list[date],
    features_by_date: dict[date, dict[str, StockFeature]],
    sector_names: dict[str, str],
    sector_members: dict[str, list[str]],
    sector_pct_map: dict[tuple[date, str], float],
) -> list[dict[str, Any]]:
    """Score concept boards across the last <=5 days; top-5 on >=2 days are mainlines."""
    top5_days: dict[str, int] = defaultdict(int)
    latest_scores: dict[str, dict[str, Any]] = {}
    recent_dates = window_dates[-5:]

    for d in recent_dates:
        day_feats = features_by_date.get(d, {})
        total_market_to = sum(f.turnover for f in day_feats.values())
        zt_raw: dict[str, float] = {}
        chg_raw: dict[str, float] = {}
        to_raw: dict[str, float] = {}
        member_zt: dict[str, list[StockFeature]] = {}
        for sec_id, inst_ids in sector_members.items():
            present = [day_feats[i] for i in inst_ids if i in day_feats]
            if not present:
                continue
            zts = [f for f in present if f.limit_state in {"limit_up", "one_word_up"}]
            member_zt[sec_id] = zts
            zt_raw[sec_id] = float(len(zts))
            if (d, sec_id) in sector_pct_map:
                chg_raw[sec_id] = sector_pct_map[(d, sec_id)]
            else:
                pcts = [f.pct_change for f in present if f.pct_change is not None]
                chg_raw[sec_id] = (sum(pcts) / len(pcts)) if pcts else 0.0
            sec_to = sum(f.turnover for f in present)
            to_raw[sec_id] = (sec_to / total_market_to * 100.0) if total_market_to > 0 else 0.0

        zt_rank = _percentile_ranks(zt_raw)
        chg_rank = _percentile_ranks(chg_raw)
        to_rank = _percentile_ranks(to_raw)
        day_scores = {
            sec_id: 0.4 * zt_rank[sec_id] + 0.3 * chg_rank[sec_id] + 0.3 * to_rank[sec_id]
            for sec_id in zt_raw
        }
        ranked = sorted(day_scores.items(), key=lambda item: item[1], reverse=True)
        for sec_id, _sc in ranked[:5]:
            top5_days[sec_id] += 1
        if d == recent_dates[-1]:
            for sec_id, sc in ranked:
                latest_scores[sec_id] = {
                    "sector_id": sec_id,
                    "sector_name": sector_names[sec_id],
                    "score": round(sc * 100.0, 1),
                    "zt_count": int(zt_raw[sec_id]),
                    "pct_change": round(chg_raw[sec_id], 2),
                    "turnover_share_pct": round(to_raw[sec_id], 2),
                    "top5_days_5d": top5_days[sec_id],
                    "is_mainline": False,
                    "reasons": [],
                }

    # Re-apply final top5_days count after loop finishes and flag mainlines
    results: list[dict[str, Any]] = []
    for sec_id, info in latest_scores.items():
        days_in_top5 = top5_days.get(sec_id, 0)
        is_mainline = days_in_top5 >= 2
        info["top5_days_5d"] = days_in_top5
        info["is_mainline"] = is_mainline
        reasons = [
            f"涨停 {info['zt_count']} 家",
            f"板块涨幅 {info['pct_change']:+.2f}%",
            f"成交额占比 {info['turnover_share_pct']:.2f}%",
            f"近 {len(recent_dates)} 日有 {days_in_top5} 日排名前 5",
        ]
        if is_mainline:
            reasons.append("符合主线标准（持续前 5）")
        info["reasons"] = reasons
        results.append(info)
    results.sort(key=lambda item: (item["is_mainline"], item["score"]), reverse=True)
    return results


def _emotion_summary(
    day_feats: list[StockFeature],
    prev_feats: list[StockFeature],
) -> dict[str, Any]:
    def _stats(feats: list[StockFeature]) -> dict[str, Any]:
        zt = [f for f in feats if f.limit_state in {"limit_up", "one_word_up"}]
        zb = [f for f in feats if f.limit_state == "touched_up"]
        dt = [f for f in feats if f.limit_state == "limit_down"]
        up = [f for f in feats if (f.pct_change or 0.0) > 0]
        known_pct = [f for f in feats if f.pct_change is not None]
        max_streak = max((f.streak or 0 for f in zt), default=0)
        zb_rate = (len(zb) / (len(zt) + len(zb)) * 100.0) if (zt or zb) else None
        up_ratio = (len(up) / len(known_pct) * 100.0) if known_pct else None
        return {
            "zt_count": len(zt),
            "zb_count": len(zb),
            "dt_count": len(dt),
            "zb_rate_pct": round(zb_rate, 1) if zb_rate is not None else None,
            "up_ratio_pct": round(up_ratio, 1) if up_ratio is not None else None,
            "max_board": max_streak,
        }

    cur = _stats(day_feats)
    prev = _stats(prev_feats) if prev_feats else None
    prev_map = {f.instrument_id: f for f in prev_feats}
    promo_base = [
        f
        for f in day_feats
        if f.instrument_id in prev_map and prev_map[f.instrument_id].streak == 1
    ]
    promoted = [f for f in promo_base if f.limit_state in {"limit_up", "one_word_up"}]
    promo_rate = round(len(promoted) / len(promo_base) * 100.0, 1) if promo_base else None
    cur["promotion_1to2_pct"] = promo_rate

    zt_n = cur["zt_count"]
    dt_n = cur["dt_count"]
    zb_r = cur["zb_rate_pct"] or 0.0
    max_b = cur["max_board"]
    if zt_n < 25 and dt_n >= 15:
        phase, desc = "冰点", "亏钱效应明显，管住手多看少动。"
    elif prev and zt_n > prev["zt_count"] and (cur["up_ratio_pct"] or 0) >= 55 and max_b >= 3:
        phase, desc = "发酵", "主线清晰、赚钱效应扩散，可围绕前排和中军操作。"
    elif zt_n >= 70 and zb_r < 25 and (cur["up_ratio_pct"] or 0) >= 65:
        phase, desc = "高潮", "情绪一致过热，注意次日分歧，谨慎追高。"
    elif prev and (dt_n > prev["dt_count"] * 1.5 + 5 or zb_r >= 40):
        phase, desc = "退潮", "炸板率高或跌停增多，优先控仓止损，只看最强活口。"
    else:
        phase, desc = "修复", "情绪温和试探，控制仓位做主线分歧低吸。"

    cur["phase"] = phase
    cur["summary"] = desc
    cur["prev"] = prev
    return cur


def _entry_plan_for_stock(
    f: StockFeature, role: str
) -> tuple[list[dict[str, Any]], float | None, str]:
    ma5 = round(f.ma5, 2) if f.ma5 is not None else None
    ma10 = round(f.ma10, 2) if f.ma10 is not None else None
    if role in {"空间龙", "前排"}:
        stop = round(f.low, 2)
        conditions = [
            {
                "kind": "open_pct_between",
                "low": 0.0,
                "high": 5.0,
                "label": "开盘涨幅 0% ~ +5%（拒绝核按钮或过度一致高开）",
            },
            {
                "kind": "price_above",
                "value": round(f.close, 2),
                "label": f"盘中翻红站稳昨收 {f.close:.2f} 元（弱转强确认）",
            },
            {
                "kind": "stop_below",
                "value": stop,
                "label": f"跌破昨日最低 {stop:.2f} 元止损",
            },
        ]
        summary = f"高开 0~5% 且站稳 {f.close:.2f} 元考虑低吸/试错；跌破 {stop:.2f} 严格止损。"
        return conditions, stop, summary

    # 容量中军：回踩 MA5 ±1%
    anchor = ma5 or round(f.close, 2)
    low_band = round(anchor * 0.99, 2)
    high_band = round(anchor * 1.01, 2)
    stop = round((ma10 or anchor * 0.96) * 0.98, 2)
    conditions = [
        {
            "kind": "price_between",
            "low": low_band,
            "high": high_band,
            "label": f"回踩 5 日线 {anchor:.2f} ±1%（{low_band:.2f} ~ {high_band:.2f} 元）",
        },
        {
            "kind": "stop_below",
            "value": stop,
            "label": f"跌破 10 日线×0.98（{stop:.2f} 元）止损",
        },
    ]
    summary = f"不追高，等回踩 {low_band:.2f}~{high_band:.2f} 元分批低吸；跌破 {stop:.2f} 止损。"
    return conditions, stop, summary


def build_daily_review(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    *,
    min_coverage_ratio: float = 0.80,
) -> dict[str, Any]:
    """Generate the complete beginner daily review payload for ``trade_date``."""
    total_active = connection.execute(
        "SELECT COUNT(*) FROM instrument_master WHERE LOWER(status) = 'active'"
    ).fetchone()[0]
    covered = connection.execute(
        "SELECT COUNT(DISTINCT instrument_id) FROM daily_bars WHERE trade_date = ?",
        [trade_date],
    ).fetchone()[0]
    if total_active == 0 or (covered / total_active) < min_coverage_ratio:
        raise ReviewDataIncompleteError(
            f"{trade_date} 日线覆盖不足（{covered}/{total_active}，需 ≥{min_coverage_ratio:.0%}）。"
            "请先运行 .\\scripts\\Sync-ReviewData.ps1 补全数据。"
        )

    sector_names, sector_members = load_concept_memberships(connection)
    if not sector_members:
        raise ReviewDataIncompleteError(
            "尚无概念板块成分数据，无法识别主线。请先运行 .\\scripts\\Sync-ReviewData.ps1。"
        )

    cal_rows = connection.execute(
        """
        SELECT DISTINCT trade_date FROM daily_bars
        WHERE trade_date <= ?
        ORDER BY trade_date DESC
        LIMIT 6
        """,
        [trade_date],
    ).fetchall()
    recent_dates = sorted(r[0] for r in cal_rows)
    if not recent_dates or recent_dates[-1] != trade_date:
        raise ReviewDataIncompleteError(f"{trade_date} 暂无日线数据。")

    feats = load_features(connection, recent_dates[0], trade_date)
    by_date: dict[date, dict[str, StockFeature]] = defaultdict(dict)
    for f in feats:
        by_date[f.trade_date][f.instrument_id] = f

    day_map = by_date.get(trade_date, {})
    day_list = list(day_map.values())
    prev_list = list(by_date.get(recent_dates[-2], {}).values()) if len(recent_dates) >= 2 else []

    sector_pct_map = load_sector_daily_pct(connection, recent_dates[0], trade_date)
    themes = score_themes_on_window(
        recent_dates, by_date, sector_names, sector_members, sector_pct_map
    )
    mainlines = [t for t in themes if t["is_mainline"]]
    mainline_ids = {t["sector_id"] for t in mainlines}

    # Build inverse index: stock -> mainline names
    stock_mainlines: dict[str, list[str]] = defaultdict(list)
    for sid in mainline_ids:
        sname = sector_names[sid]
        for inst_id in sector_members.get(sid, []):
            stock_mainlines[inst_id].append(sname)

    # Limit-up ladder (grouped by streak)
    zt_stocks = [f for f in day_list if f.limit_state in {"limit_up", "one_word_up"}]
    max_board = max((f.streak or 0 for f in zt_stocks), default=0)
    ladder_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for f in zt_stocks:
        h = f.streak or 1
        ladder_map[h].append(
            {
                "instrument_id": f.instrument_id,
                "name": f.name,
                "streak": h,
                "pct_change": round(f.pct_change, 2) if f.pct_change is not None else None,
                "one_word": f.limit_state == "one_word_up",
                "mainlines": stock_mainlines.get(f.instrument_id, [])[:3],
                "is_space_dragon": h == max_board and max_board >= 2,
            }
        )
    ladder = [
        {"board": b, "stocks": sorted(items, key=lambda x: x["instrument_id"])}
        for b, items in sorted(ladder_map.items(), reverse=True)
    ]

    # Roles
    dragons: list[dict[str, Any]] = []
    seen_dragons: set[str] = set()
    if max_board >= 2:
        for f in zt_stocks:
            if f.streak == max_board:
                seen_dragons.add(f.instrument_id)
                dragons.append(
                    {
                        "instrument_id": f.instrument_id,
                        "name": f.name,
                        "role": "空间龙",
                        "streak": f.streak,
                        "close": round(f.close, 2),
                        "pct_change": round(f.pct_change, 2) if f.pct_change is not None else None,
                        "float_mv": round(f.float_mv, 1) if f.float_mv is not None else None,
                        "turnover_yi": round(f.turnover / 1e8, 2),
                        "mainlines": stock_mainlines.get(f.instrument_id, [])[:3],
                        "reasons": [
                            f"全市场最高 {f.streak} 连板",
                            "一字板（注意买不到风险）"
                            if f.limit_state == "one_word_up"
                            else "换手板",
                        ],
                    }
                )

    core_stocks: list[dict[str, Any]] = []
    front_runners: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen_core: set[str] = set()
    seen_front: set[str] = set()

    for ml in mainlines:
        sid = ml["sector_id"]
        sname = ml["sector_name"]
        members = [day_map[i] for i in sector_members.get(sid, []) if i in day_map]
        if not members:
            continue
        # Mainline median 5d return for laggard warning
        ret5s = [f.ret_5d for f in members if f.ret_5d is not None]
        med_ret5 = median(ret5s) if ret5s else 0.0

        # Capacity cores: float_mv >= 200亿, top 3 turnover inside mainline, close > ma5 & ma10
        by_to = sorted(members, key=lambda x: x.turnover, reverse=True)
        top3_to_ids = {x.instrument_id for x in by_to[:3]}
        for f in by_to:
            if (
                f.instrument_id in top3_to_ids
                and (f.float_mv or 0) >= 200.0
                and f.ma5 is not None
                and f.ma10 is not None
                and f.close > f.ma5
                and f.close > f.ma10
                and f.instrument_id not in seen_core
            ):
                seen_core.add(f.instrument_id)
                core_stocks.append(
                    {
                        "instrument_id": f.instrument_id,
                        "name": f.name,
                        "role": "容量中军",
                        "mainline": sname,
                        "close": round(f.close, 2),
                        "pct_change": round(f.pct_change, 2) if f.pct_change is not None else None,
                        "float_mv": round(f.float_mv, 1) if f.float_mv is not None else None,
                        "turnover_yi": round(f.turnover / 1e8, 2),
                        "reasons": [
                            f"主线「{sname}」成交额前 3（{f.turnover / 1e8:.1f} 亿）",
                            f"流通市值 {f.float_mv:.0f} 亿 ≥ 200 亿",
                            f"收盘站上 5/10 日线（MA5={f.ma5:.2f}, MA10={f.ma10:.2f}）",
                        ],
                    }
                )

        # Front runners: mainline limit-up with streak >= 2
        for f in members:
            if (
                f.limit_state in {"limit_up", "one_word_up"}
                and (f.streak or 0) >= 2
                and f.instrument_id not in seen_dragons
                and f.instrument_id not in seen_front
            ):
                seen_front.add(f.instrument_id)
                front_runners.append(
                    {
                        "instrument_id": f.instrument_id,
                        "name": f.name,
                        "role": "前排",
                        "mainline": sname,
                        "streak": f.streak,
                        "close": round(f.close, 2),
                        "pct_change": round(f.pct_change, 2) if f.pct_change is not None else None,
                        "reasons": [
                            f"主线「{sname}」当日涨停，{f.streak} 连板",
                        ],
                    }
                )

        # Laggard warnings inside mainline (cap per mainline for readability)
        laggards = [
            f
            for f in members
            if f.limit_state not in {"limit_up", "one_word_up"}
            and f.ret_5d is not None
            and f.ret_5d < med_ret5
            and (f.pct_change or 0.0) > 1.0
        ]
        laggards.sort(key=lambda x: x.turnover, reverse=True)
        for f in laggards[:2]:
            warnings.append(
                {
                    "instrument_id": f.instrument_id,
                    "name": f.name,
                    "tag": "低位跟风",
                    "mainline": sname,
                    "pct_change": round(f.pct_change, 2) if f.pct_change is not None else None,
                    "ret_5d": round(f.ret_5d, 2) if f.ret_5d is not None else None,
                    "reason": (
                        f"属于「{sname}」但 5 日涨幅 {f.ret_5d:+.1f}% 低于主线中位数 "
                        f"{med_ret5:+.1f}% 且未涨停，属于跟风股，新手容易买完不涨反跌。"
                    ),
                }
            )

    # Non-mainline active warnings
    non_main = [
        f
        for f in day_list
        if f.instrument_id not in stock_mainlines
        and (f.pct_change or 0.0) > 3.0
        and f.limit_state not in {"limit_up", "one_word_up"}
    ]
    non_main.sort(key=lambda x: x.turnover, reverse=True)
    for f in non_main[:3]:
        warnings.append(
            {
                "instrument_id": f.instrument_id,
                "name": f.name,
                "tag": "非主线",
                "mainline": None,
                "pct_change": round(f.pct_change, 2) if f.pct_change is not None else None,
                "ret_5d": round(f.ret_5d, 2) if f.ret_5d is not None else None,
                "reason": "不属于任何主线题材，资金持续性弱，冲高易回落，避免重仓。",
            }
        )

    # Next-day watchlist (<= 10): dragons -> cores -> front-runners
    watchlist: list[dict[str, Any]] = []
    used_wl: set[str] = set()
    for group, role in ((dragons, "空间龙"), (core_stocks, "容量中军"), (front_runners, "前排")):
        for item in group:
            if len(watchlist) >= 10:
                break
            iid = item["instrument_id"]
            if iid in used_wl:
                continue
            used_wl.add(iid)
            f = day_map[iid]
            conditions, stop, summary = _entry_plan_for_stock(f, role)
            watchlist.append(
                {
                    "instrument_id": iid,
                    "name": f.name,
                    "role": role,
                    "mainline": item.get("mainline")
                    or (", ".join(item.get("mainlines") or []) or None),
                    "prev_close": round(f.close, 2),
                    "streak": f.streak,
                    "ma5": round(f.ma5, 2) if f.ma5 is not None else None,
                    "ma10": round(f.ma10, 2) if f.ma10 is not None else None,
                    "stop_price": stop,
                    "entry_summary": summary,
                    "entry_conditions": conditions,
                    "reasons": item.get("reasons", []),
                }
            )

    # Optional pool enrichment from review_limit_pool (first seal time, open count)
    pool_rows = connection.execute(
        """
        SELECT instrument_id, first_seal_time, open_count, seal_amount
        FROM review_limit_pool
        WHERE trade_date = ? AND pool = 'zt'
        """,
        [trade_date],
    ).fetchall()
    pool_info = {
        r[0]: {
            "first_seal_time": r[1],
            "open_count": r[2],
            "seal_amount_wan": round(float(r[3]) / 10000.0, 1) if r[3] is not None else None,
        }
        for r in pool_rows
    }
    for row in ladder:
        for st in row["stocks"]:
            extra = pool_info.get(st["instrument_id"])
            if extra:
                st.update(extra)

    max_asof_row = connection.execute(
        "SELECT MAX(source_asof) FROM daily_bars WHERE trade_date = ?",
        [trade_date],
    ).fetchone()
    last_sync_dt = max_asof_row[0] if max_asof_row else None
    is_intraday_partial = False
    last_sync_iso: str | None = None
    if last_sync_dt is not None:
        dt_utc = (
            last_sync_dt if last_sync_dt.tzinfo is not None else last_sync_dt.replace(tzinfo=UTC)
        )
        dt_sh = dt_utc.astimezone(_SHANGHAI_TZ)
        last_sync_iso = dt_sh.isoformat()
        if dt_sh.date() == trade_date and (dt_sh.hour * 100 + dt_sh.minute) < 1505:
            is_intraday_partial = True

    return {
        "trade_date": trade_date.isoformat(),
        "coverage": {
            "covered_instruments": covered,
            "total_active_instruments": total_active,
            "coverage_pct": round(covered / total_active * 100.0, 1) if total_active else 0.0,
        },
        "data_freshness": {
            "last_sync_at": last_sync_iso,
            "is_intraday_partial": is_intraday_partial,
        },
        "emotion": _emotion_summary(day_list, prev_list),
        "themes": themes[:12],
        "mainlines": mainlines,
        "ladder": ladder,
        "dragons": dragons,
        "core_stocks": core_stocks,
        "front_runners": front_runners,
        "warnings": warnings,
        "watchlist": watchlist,
        "data_notes": [
            "历史日线采用腾讯前复权（qfq）以消除除权除息假暴跌；除权前的历史涨停价判定可能存在极小舍入误差。",
            "历史市值使用最新快照股本 × 当日收盘价近似估算。",
            "首次封板时间与炸板次数来自东方财富涨停池（若当日已同步）。",
        ],
    }


def evaluate_entry_conditions(
    conditions: list[dict[str, Any]],
    *,
    price: float,
    open_price: float,
    prev_close: float,
) -> tuple[list[dict[str, Any]], bool, bool]:
    """Evaluate structured entry conditions against a live quote."""
    open_pct = ((open_price / prev_close) - 1.0) * 100.0 if prev_close > 0 else None
    evaluated: list[dict[str, Any]] = []
    entry_checks: list[bool] = []
    stop_hit = False
    for cond in conditions:
        kind = cond.get("kind")
        met = False
        if kind == "open_pct_between" and open_pct is not None:
            met = float(cond["low"]) <= open_pct <= float(cond["high"])
            entry_checks.append(met)
        elif kind == "price_between":
            met = float(cond["low"]) <= price <= float(cond["high"])
            entry_checks.append(met)
        elif kind == "price_above":
            met = price >= float(cond["value"])
            entry_checks.append(met)
        elif kind == "stop_below":
            met = price <= float(cond["value"])
            if met:
                stop_hit = True
        evaluated.append({**cond, "met": met})
    entry_triggered = bool(entry_checks) and all(entry_checks) and not stop_hit
    return evaluated, entry_triggered, stop_hit


def serialize_feature(f: StockFeature) -> dict[str, Any]:
    return asdict(f)


def trading_session_fraction(now_sh: datetime) -> float | None:
    """Fraction of the 240-minute A-share session elapsed (conservative floor early on)."""
    if now_sh.weekday() >= 5:
        return 1.0
    hhmm = now_sh.hour * 100 + now_sh.minute
    if hhmm < 930:
        return None
    if hhmm < 1000:
        elapsed = (now_sh.hour - 9) * 60 + (now_sh.minute - 30)
        return max(elapsed / 240.0, 0.25)
    if hhmm <= 1130:
        elapsed = (now_sh.hour - 9) * 60 + (now_sh.minute - 30)
        return elapsed / 240.0
    if hhmm < 1300:
        return 0.50
    if hhmm < 1500:
        afternoon = (now_sh.hour - 13) * 60 + now_sh.minute
        return (120.0 + afternoon) / 240.0
    return 1.0


def compute_concept_trend_stats(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
) -> dict[str, dict[str, Any]]:
    """Compute synthetic MA5/MA10/MA20, 5d/20d return, and 5d avg turnover per concept."""
    from datetime import timedelta

    lookback_start = trade_date - timedelta(days=50)
    rows = connection.execute(
        """
        WITH bar_rets AS (
            SELECT
                trade_date,
                instrument_id,
                CAST(close AS DOUBLE) AS close,
                COALESCE(CAST(turnover AS DOUBLE), 0.0) AS turnover,
                LAG(CAST(close AS DOUBLE)) OVER (
                    PARTITION BY instrument_id ORDER BY trade_date
                ) AS prev_close
            FROM daily_bars
            WHERE trade_date BETWEEN ? AND ?
        ),
        concept_daily AS (
            SELECT
                sm.sector_name,
                br.trade_date,
                AVG(CASE WHEN br.prev_close > 0 THEN br.close / br.prev_close - 1.0 END) AS avg_ret,
                SUM(br.turnover) AS sec_turnover
            FROM bar_rets br
            JOIN sector_membership mem
              ON mem.instrument_id = br.instrument_id AND mem.effective_to IS NULL
            JOIN sector_master sm
              ON sm.sector_id = mem.sector_id AND sm.sector_type = 'concept'
            WHERE br.prev_close IS NOT NULL
            GROUP BY sm.sector_name, br.trade_date
        )
        SELECT sector_name, trade_date, COALESCE(avg_ret, 0.0), COALESCE(sec_turnover, 0.0)
        FROM concept_daily
        ORDER BY sector_name, trade_date
        """,
        [lookback_start, trade_date],
    ).fetchall()

    grouped: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for sec_name, _d, avg_ret, sec_to in rows:
        name = str(sec_name).strip()
        if name in NOISE_CONCEPTS:
            continue
        grouped[name].append((float(avg_ret), float(sec_to)))

    stats: dict[str, dict[str, Any]] = {}
    for name, series in grouped.items():
        tail = series[-25:]
        if not tail:
            continue
        idx_vals: list[float] = []
        to_vals: list[float] = []
        level = 100.0
        for ret, sec_to in tail:
            level *= 1.0 + ret
            idx_vals.append(level)
            to_vals.append(sec_to / 1e8)
        last_close = idx_vals[-1]
        ma5 = sum(idx_vals[-5:]) / min(len(idx_vals), 5)
        ma10 = sum(idx_vals[-10:]) / min(len(idx_vals), 10)
        ma20 = sum(idx_vals[-20:]) / min(len(idx_vals), 20)
        ret_5d = ((last_close / idx_vals[-6]) - 1.0) * 100.0 if len(idx_vals) >= 6 else None
        ret_20d = ((last_close / idx_vals[-21]) - 1.0) * 100.0 if len(idx_vals) >= 21 else None
        avg_to_5d = sum(to_vals[-5:]) / min(len(to_vals), 5)
        above_ma10 = last_close >= ma10
        above_ma20 = last_close >= ma20
        if above_ma10 and above_ma20 and last_close >= ma5:
            ma_status = "多头趋势"
        elif above_ma20:
            ma_status = "站上MA20"
        else:
            ma_status = "MA20下方"
        stats[name] = {
            "last_close": last_close,
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "ret_5d": round(ret_5d, 2) if ret_5d is not None else None,
            "ret_20d": round(ret_20d, 2) if ret_20d is not None else None,
            "avg_turnover_5d_yi": round(avg_to_5d, 2),
            "above_ma10": above_ma10,
            "above_ma20": above_ma20,
            "ma_status": ma_status,
        }
    return stats


def classify_live_theme(
    board: dict[str, Any],
    *,
    prior_top5_days: int,
    was_mainline: bool,
    trend: dict[str, Any] | None,
    session_fraction: float | None,
) -> dict[str, Any]:
    """Classify a live concept board using prior ranking, MA trend, and volume ratio."""
    pct = float(board.get("pct_change") or 0.0)
    rank = int(board.get("live_rank") or 999)
    live_to = board.get("turnover_yi")
    leader_pct = float(board.get("leader_pct") or 0.0)

    vol_ratio: float | None = None
    ma_status: str | None = None
    ret_20d: float | None = None
    above_ma10 = False
    above_ma20 = False
    live_above_ma20 = False

    if trend:
        ma_status = trend["ma_status"]
        ret_20d = trend["ret_20d"]
        above_ma10 = bool(trend["above_ma10"])
        above_ma20 = bool(trend["above_ma20"])
        live_close = trend["last_close"] * (1.0 + pct / 100.0)
        live_above_ma20 = live_close >= trend["ma20"]
        if not above_ma20 and live_above_ma20:
            ma_status = "突破MA20"
        elif above_ma10 and above_ma20 and live_close >= trend["ma5"]:
            ma_status = "多头趋势"
        elif live_above_ma20:
            ma_status = "站上MA20"
        else:
            ma_status = "MA20下方"
        avg_to_5d = float(trend["avg_turnover_5d_yi"] or 0.0)
        if session_fraction and session_fraction > 0 and live_to and avg_to_5d > 0:
            vol_ratio = round((float(live_to) / session_fraction) / avg_to_5d, 2)

    if rank <= 5 and was_mainline:
        if live_above_ma20 or trend is None:
            verdict = "主线延续"
            reason = (
                f"今日实时第 {rank}，近 5 日已 {prior_top5_days} 日前 5 且站稳 MA20，持续性最强。"
            )
        else:
            verdict = "主线反抽"
            reason = f"前期主线今日反弹至第 {rank}，但仍处 MA20 下方，注意压力位承接。"
    elif rank <= 5 and prior_top5_days == 1:
        verdict = "二次发酵"
        reason = f"今日实时第 {rank}，前期已有 1 日进前 5，观察能否放量确立新主线。"
    elif rank <= 5 and above_ma10 and above_ma20 and (vol_ratio is None or vol_ratio >= 1.1):
        verdict = "趋势加速"
        vr_txt = f"量比 {vol_ratio}" if vol_ratio is not None else "量能待确认"
        reason = f"前期虽未进前 5，但已稳居 MA10/MA20 上方多头趋势且今日{vr_txt}加速。"
    elif (
        rank <= 5
        and live_above_ma20
        and vol_ratio is not None
        and vol_ratio >= 1.5
        and leader_pct >= 7.0
    ):
        verdict = "新题材首启"
        reason = (
            f"放量（预计量比 {vol_ratio}）{ma_status}，"
            f"领涨股 {leader_pct:+.1f}%，关注收盘能否站稳。"
        )
    elif rank <= 5:
        verdict = "⚠️高概率一日游"
        hints: list[str] = []
        if trend and not live_above_ma20:
            hints.append("仍在 MA20 下方属超跌反抽")
        if vol_ratio is not None and vol_ratio < 1.5:
            hints.append(f"量能不足（预计量比 {vol_ratio}）")
        if leader_pct < 7.0:
            hints.append(f"领涨力度偏弱（{leader_pct:+.1f}%）")
        detail = "、".join(hints) if hints else "前期无持续性"
        reason = f"今日冲至第 {rank}，但{detail}，警惕电风扇轮动，切勿急追。"
    elif was_mainline:
        verdict = "主线轮动"
        reason = f"前期主线今日暂排第 {rank}，保持跟踪核心与中军承接。"
    else:
        verdict = "普通轮动"
        reason = f"今日排第 {rank}，前期无持续性，观望为主。"

    return {
        **board,
        "prior_top5_days": prior_top5_days,
        "was_mainline": was_mainline,
        "ma_status": ma_status,
        "ret_20d": ret_20d,
        "vol_ratio": vol_ratio,
        "verdict": verdict,
        "reason": reason,
    }
