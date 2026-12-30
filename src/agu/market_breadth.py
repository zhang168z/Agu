"""Point-in-time market breadth calculations from available daily bars."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

import duckdb


@dataclass(frozen=True, slots=True)
class MarketBreadth:
    trade_date: date
    asof: datetime
    observed_count: int
    advancers: int
    decliners: int
    unchanged: int
    missing_previous_count: int
    median_return_pct: float | None

    @property
    def advance_decline_ratio(self) -> float | None:
        if self.decliners == 0:
            return None if self.advancers == 0 else float("inf")
        return self.advancers / self.decliners

    @property
    def advance_ratio_pct(self) -> float | None:
        comparable = self.advancers + self.decliners + self.unchanged
        return None if comparable == 0 else self.advancers / comparable * 100


def calculate_market_breadth(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    *,
    asof: datetime,
) -> MarketBreadth:
    """Calculate breadth using only source snapshots available at the supplied cutoff."""
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    row = connection.execute(
        """
        WITH current_bars AS (
            SELECT b.instrument_id, b.close, c.previous_trade_date
            FROM daily_bars b
            JOIN instrument_master i ON i.instrument_id = b.instrument_id
            JOIN trade_calendar c
              ON c.exchange = i.exchange AND c.trade_date = b.trade_date
            WHERE b.trade_date = ?
              AND c.is_open
              AND b.source_asof IS NOT NULL
              AND b.source_asof <= ?
        ),
        comparable AS (
            SELECT current_bars.instrument_id,
                   current_bars.close AS current_close,
                   previous.close AS previous_close
            FROM current_bars
            LEFT JOIN daily_bars previous
              ON previous.instrument_id = current_bars.instrument_id
             AND previous.trade_date = current_bars.previous_trade_date
             AND previous.source_asof IS NOT NULL
             AND previous.source_asof <= ?
        )
        SELECT
            COUNT(*) AS observed_count,
            COUNT(*) FILTER (
                WHERE previous_close IS NOT NULL AND current_close > previous_close
            ) AS advancers,
            COUNT(*) FILTER (
                WHERE previous_close IS NOT NULL AND current_close < previous_close
            ) AS decliners,
            COUNT(*) FILTER (
                WHERE previous_close IS NOT NULL AND current_close = previous_close
            ) AS unchanged,
            COUNT(*) FILTER (WHERE previous_close IS NULL) AS missing_previous_count,
            median(
                (current_close / previous_close - 1) * 100
            ) FILTER (
                WHERE previous_close IS NOT NULL AND previous_close > 0
            ) AS median_return_pct
        FROM comparable
        """,
        [trade_date, cutoff, cutoff],
    ).fetchone()
    return MarketBreadth(
        trade_date=trade_date,
        asof=cutoff,
        observed_count=int(row[0]),
        advancers=int(row[1]),
        decliners=int(row[2]),
        unchanged=int(row[3]),
        missing_previous_count=int(row[4]),
        median_return_pct=None if row[5] is None else float(row[5]),
    )
