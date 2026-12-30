"""Point-in-time trend and risk indicators for broad-market indices."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import sqrt
from statistics import stdev

import duckdb


@dataclass(frozen=True, slots=True)
class IndexRegime:
    index_id: str
    requested_trade_date: date
    asof: datetime
    latest_trade_date: date | None
    observed_bars: int
    latest_close: float | None
    return_5d_pct: float | None
    return_20d_pct: float | None
    sma20: float | None
    sma60: float | None
    annualized_volatility_20d_pct: float | None
    max_drawdown_60d_pct: float | None
    trend_signal: str


def calculate_index_regime(
    connection: duckdb.DuckDBPyConnection,
    index_id: str,
    trade_date: date,
    *,
    asof: datetime,
) -> IndexRegime:
    """Use only index-bar snapshots published by the supplied timezone-aware cutoff."""
    if not index_id.strip():
        raise ValueError("index_id cannot be empty")
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    rows = connection.execute(
        """
        SELECT trade_date, close
        FROM index_daily_bars
        WHERE index_id = ?
          AND trade_date <= ?
          AND source_asof IS NOT NULL
          AND source_asof <= ?
        ORDER BY trade_date DESC
        LIMIT 60
        """,
        [index_id, trade_date, cutoff],
    ).fetchall()
    rows.reverse()
    count = len(rows)
    if not rows:
        return IndexRegime(
            index_id=index_id,
            requested_trade_date=trade_date,
            asof=cutoff,
            latest_trade_date=None,
            observed_bars=0,
            latest_close=None,
            return_5d_pct=None,
            return_20d_pct=None,
            sma20=None,
            sma60=None,
            annualized_volatility_20d_pct=None,
            max_drawdown_60d_pct=None,
            trend_signal="no_data",
        )

    closes = [float(row[1]) for row in rows]
    latest = closes[-1]
    return_5d = (
        (latest / closes[-6] - 1) * 100 if count >= 6 and closes[-6] > 0 else None
    )
    return_20d = (
        (latest / closes[-21] - 1) * 100 if count >= 21 and closes[-21] > 0 else None
    )
    sma20 = sum(closes[-20:]) / 20 if count >= 20 else None
    sma60 = sum(closes) / 60 if count >= 60 else None
    returns = [
        closes[index] / closes[index - 1] - 1
        for index in range(1, count)
        if closes[index - 1] > 0
    ]
    volatility = (
        stdev(returns[-20:]) * sqrt(252) * 100
        if len(returns) >= 20
        else None
    )
    peak = closes[0]
    drawdowns = []
    for close in closes:
        peak = max(peak, close)
        if peak > 0:
            drawdowns.append((close / peak - 1) * 100)
    max_drawdown = min(drawdowns) if drawdowns else None
    if sma20 is None:
        signal = "insufficient_history"
    elif latest > sma20 and (sma60 is None or latest > sma60):
        signal = "above_moving_averages"
    elif latest < sma20 and (sma60 is None or latest < sma60):
        signal = "below_moving_averages"
    else:
        signal = "mixed"
    return IndexRegime(
        index_id=index_id,
        requested_trade_date=trade_date,
        asof=cutoff,
        latest_trade_date=rows[-1][0],
        observed_bars=count,
        latest_close=latest,
        return_5d_pct=return_5d,
        return_20d_pct=return_20d,
        sma20=sma20,
        sma60=sma60,
        annualized_volatility_20d_pct=volatility,
        max_drawdown_60d_pct=max_drawdown,
        trend_signal=signal,
    )
