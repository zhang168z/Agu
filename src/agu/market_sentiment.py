"""Point-in-time multi-index overview, style divergence, and sentiment trend series."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

import duckdb

from agu.index_regime import IndexRegime, calculate_index_regime

DEFAULT_OVERVIEW_INDICES = ("000001.SH", "000300.SH", "399001.SZ", "399006.SZ")


@dataclass(frozen=True, slots=True)
class StyleDivergence:
    large_cap_index_id: str
    growth_index_id: str
    growth_vs_large_5d_pct: float | None
    growth_vs_large_20d_pct: float | None
    style_bias: str


@dataclass(frozen=True, slots=True)
class IndicesOverview:
    trade_date: date
    asof: datetime
    items: tuple[IndexRegime, ...]
    bullish_count: int
    mixed_count: int
    bearish_count: int
    unavailable_count: int
    style_divergence: StyleDivergence


@dataclass(frozen=True, slots=True)
class SentimentTrendPoint:
    trade_date: date
    observed_count: int
    advancers: int
    decliners: int
    unchanged: int
    advance_ratio_pct: float | None
    median_return_pct: float | None
    total_turnover: Decimal | None
    up_5pct_count: int
    down_5pct_count: int
    net_strong_count: int
    limit_up_proxy_count: int = 0
    limit_down_proxy_count: int = 0
    big_drawdown_count: int = 0
    volume_ratio_5d: float | None = None
    volume_ratio_20d: float | None = None
    prev_limit_up_premium_pct: float | None = None


@dataclass(frozen=True, slots=True)
class SentimentTrend:
    trade_date: date
    asof: datetime
    lookback_sessions: int
    sessions_count: int
    strong_breadth_sessions: int
    weak_breadth_sessions: int
    latest_advance_ratio_pct: float | None
    latest_net_strong_count: int | None
    items: tuple[SentimentTrendPoint, ...]


def calculate_indices_overview(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    *,
    asof: datetime,
    index_ids: Sequence[str] = DEFAULT_OVERVIEW_INDICES,
) -> IndicesOverview:
    """Compute regime snapshots across multiple indices and large-vs-growth style spread."""
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone")
    normalized_ids = tuple(
        dict.fromkeys(item.strip().upper() for item in index_ids if item and item.strip())
    )
    if not 1 <= len(normalized_ids) <= 20:
        raise ValueError("index_ids must contain between 1 and 20 indices")

    items: list[IndexRegime] = []
    bullish = 0
    mixed = 0
    bearish = 0
    unavailable = 0
    by_id: dict[str, IndexRegime] = {}

    for idx_id in normalized_ids:
        regime = calculate_index_regime(connection, idx_id, trade_date, asof=asof)
        items.append(regime)
        by_id[idx_id] = regime
        if regime.trend_signal == "above_moving_averages":
            bullish += 1
        elif regime.trend_signal == "mixed":
            mixed += 1
        elif regime.trend_signal == "below_moving_averages":
            bearish += 1
        else:
            unavailable += 1

    large_id = "000300.SH"
    growth_id = "399006.SZ"
    large = by_id.get(large_id)
    growth = by_id.get(growth_id)
    spread_5d: float | None = None
    spread_20d: float | None = None
    if (
        large is not None
        and growth is not None
        and large.return_5d_pct is not None
        and growth.return_5d_pct is not None
    ):
        spread_5d = round(growth.return_5d_pct - large.return_5d_pct, 4)
    if (
        large is not None
        and growth is not None
        and large.return_20d_pct is not None
        and growth.return_20d_pct is not None
    ):
        spread_20d = round(growth.return_20d_pct - large.return_20d_pct, 4)

    if spread_5d is None:
        style_bias = "unavailable"
    elif spread_5d >= 1.0:
        style_bias = "growth_led"
    elif spread_5d <= -1.0:
        style_bias = "large_cap_led"
    else:
        style_bias = "balanced"

    return IndicesOverview(
        trade_date=trade_date,
        asof=asof.astimezone(UTC),
        items=tuple(items),
        bullish_count=bullish,
        mixed_count=mixed,
        bearish_count=bearish,
        unavailable_count=unavailable,
        style_divergence=StyleDivergence(
            large_cap_index_id=large_id,
            growth_index_id=growth_id,
            growth_vs_large_5d_pct=spread_5d,
            growth_vs_large_20d_pct=spread_20d,
            style_bias=style_bias,
        ),
    )


def calculate_sentiment_trend(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    *,
    asof: datetime,
    lookback_sessions: int = 20,
) -> SentimentTrend:
    """Compute a daily breadth, turnover, and strong/weak mover time series."""
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone")
    if not 5 <= lookback_sessions <= 60:
        raise ValueError("lookback_sessions must be between 5 and 60")

    asof_utc = asof.astimezone(UTC)
    cutoff = asof_utc.replace(tzinfo=None)
    rows = connection.execute(
        """
        WITH target_dates AS (
            SELECT DISTINCT trade_date
            FROM trade_calendar
            WHERE is_open = TRUE AND trade_date <= ?
            ORDER BY trade_date DESC
            LIMIT ?
        ),
        current_bars AS (
            SELECT b.trade_date,
                   b.instrument_id,
                   b.high AS current_high,
                   b.close AS current_close,
                   b.turnover,
                   c.previous_trade_date
            FROM daily_bars b
            JOIN target_dates td ON td.trade_date = b.trade_date
            JOIN instrument_master i ON i.instrument_id = b.instrument_id
            JOIN trade_calendar c
              ON c.exchange = i.exchange AND c.trade_date = b.trade_date
            WHERE c.is_open = TRUE
              AND b.source_asof IS NOT NULL
              AND b.source_asof <= ?
        ),
        comparable AS (
            SELECT cb.trade_date,
                   cb.current_high,
                   cb.current_close,
                   cb.turnover,
                   prev.close AS previous_close,
                   CASE
                     WHEN prev.close IS NOT NULL AND prev.close > 0
                     THEN (cb.current_close / prev.close - 1) * 100
                   END AS return_pct,
                   CASE
                     WHEN cb.current_high IS NOT NULL AND cb.current_high > 0
                     THEN (cb.current_close / cb.current_high - 1) * 100
                   END AS high_to_close_pct
            FROM current_bars cb
            LEFT JOIN daily_bars prev
              ON prev.instrument_id = cb.instrument_id
             AND prev.trade_date = cb.previous_trade_date
             AND prev.source_asof IS NOT NULL
             AND prev.source_asof <= ?
        )
        SELECT
            trade_date,
            COUNT(*) AS observed_count,
            COUNT(*) FILTER (WHERE return_pct IS NOT NULL AND return_pct > 0) AS advancers,
            COUNT(*) FILTER (WHERE return_pct IS NOT NULL AND return_pct < 0) AS decliners,
            COUNT(*) FILTER (WHERE return_pct IS NOT NULL AND return_pct = 0) AS unchanged,
            median(return_pct) FILTER (WHERE return_pct IS NOT NULL) AS median_return_pct,
            SUM(turnover) AS total_turnover,
            COUNT(*) FILTER (WHERE return_pct IS NOT NULL AND return_pct >= 5) AS up_5pct_count,
            COUNT(*) FILTER (WHERE return_pct IS NOT NULL AND return_pct <= -5) AS down_5pct_count,
            COUNT(*) FILTER (WHERE return_pct IS NOT NULL AND return_pct >= 9.5) AS limit_up_proxy,
            COUNT(*) FILTER (
                WHERE return_pct IS NOT NULL AND return_pct <= -9.5
            ) AS limit_down_proxy,
            COUNT(*) FILTER (
                WHERE high_to_close_pct IS NOT NULL AND high_to_close_pct <= -5.0
            ) AS big_drawdown
        FROM comparable
        GROUP BY trade_date
        ORDER BY trade_date ASC
        """,
        [trade_date, lookback_sessions, cutoff, cutoff],
    ).fetchall()

    items: list[SentimentTrendPoint] = []
    turnover_history: list[float] = []
    strong_sessions = 0
    weak_sessions = 0
    for row in rows:
        advancers = int(row[2])
        decliners = int(row[3])
        unchanged = int(row[4])
        comparable = advancers + decliners + unchanged
        adv_ratio = (advancers / comparable * 100.0) if comparable > 0 else None
        if adv_ratio is not None:
            if adv_ratio >= 60.0:
                strong_sessions += 1
            elif adv_ratio <= 40.0:
                weak_sessions += 1
        up_5 = int(row[7])
        down_5 = int(row[8])
        total_to = None if row[6] is None else Decimal(str(row[6]))
        to_f = float(total_to) if total_to is not None else None
        vol_ratio_5d: float | None = None
        vol_ratio_20d: float | None = None
        if to_f is not None and len(turnover_history) >= 5:
            avg5 = sum(turnover_history[-5:]) / 5.0
            if avg5 > 0:
                vol_ratio_5d = round(to_f / avg5, 4)
        if to_f is not None and len(turnover_history) >= 20:
            avg20 = sum(turnover_history[-20:]) / 20.0
            if avg20 > 0:
                vol_ratio_20d = round(to_f / avg20, 4)
        if to_f is not None:
            turnover_history.append(to_f)
        items.append(
            SentimentTrendPoint(
                trade_date=row[0],
                observed_count=int(row[1]),
                advancers=advancers,
                decliners=decliners,
                unchanged=unchanged,
                advance_ratio_pct=None if adv_ratio is None else round(adv_ratio, 2),
                median_return_pct=None if row[5] is None else round(float(row[5]), 4),
                total_turnover=total_to,
                up_5pct_count=up_5,
                down_5pct_count=down_5,
                net_strong_count=up_5 - down_5,
                limit_up_proxy_count=int(row[9]),
                limit_down_proxy_count=int(row[10]),
                big_drawdown_count=int(row[11]),
                volume_ratio_5d=vol_ratio_5d,
                volume_ratio_20d=vol_ratio_20d,
            )
        )

    return SentimentTrend(
        trade_date=trade_date,
        asof=asof_utc,
        lookback_sessions=lookback_sessions,
        sessions_count=len(items),
        strong_breadth_sessions=strong_sessions,
        weak_breadth_sessions=weak_sessions,
        latest_advance_ratio_pct=items[-1].advance_ratio_pct if items else None,
        latest_net_strong_count=items[-1].net_strong_count if items else None,
        items=tuple(items),
    )
