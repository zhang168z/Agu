"""Point-in-time matched-session market turnover expansion."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class TurnoverExpansion:
    trade_date: date
    asof: datetime
    current_observed_instruments: int
    matched_previous_bars: int
    matched_turnover_instruments: int
    turnover_coverage_pct: float | None
    current_turnover: Decimal | None
    previous_turnover: Decimal | None
    expansion_pct: Decimal | None


def calculate_turnover_expansion(
    connection,
    trade_date: date,
    *,
    asof: datetime,
) -> TurnoverExpansion:
    """Compare turnover only for instruments with both sessions available as-of cutoff."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    row = connection.execute(
        """
        WITH current_bars AS (
            SELECT b.instrument_id, i.exchange, b.turnover
            FROM daily_bars b
            JOIN instrument_master i ON i.instrument_id = b.instrument_id
            JOIN trade_calendar c
              ON c.exchange = i.exchange AND c.trade_date = b.trade_date
            WHERE b.trade_date = ? AND c.is_open
              AND c.previous_trade_date IS NOT NULL
              AND b.source_asof IS NOT NULL AND b.source_asof <= ?
        ),
        matched AS (
            SELECT current_bars.instrument_id,
                   current_bars.turnover AS current_turnover,
                   previous_bars.turnover AS previous_turnover
            FROM current_bars
            JOIN trade_calendar c
              ON c.exchange = current_bars.exchange AND c.trade_date = ?
            JOIN daily_bars previous_bars
              ON previous_bars.instrument_id = current_bars.instrument_id
             AND previous_bars.trade_date = c.previous_trade_date
             AND previous_bars.source_asof IS NOT NULL
             AND previous_bars.source_asof <= ?
        )
        SELECT
            (SELECT COUNT(*) FROM current_bars),
            COUNT(*),
            COUNT(*) FILTER (
                WHERE current_turnover IS NOT NULL
                  AND previous_turnover IS NOT NULL
            ),
            SUM(current_turnover) FILTER (
                WHERE current_turnover IS NOT NULL
                  AND previous_turnover IS NOT NULL
            ),
            SUM(previous_turnover) FILTER (
                WHERE current_turnover IS NOT NULL
                  AND previous_turnover IS NOT NULL
            )
        FROM matched
        """,
        [trade_date, cutoff, trade_date, cutoff],
    ).fetchone()
    current_count = int(row[0])
    matched_count = int(row[1])
    turnover_count = int(row[2])
    current_total = None if row[3] is None else Decimal(row[3])
    previous_total = None if row[4] is None else Decimal(row[4])
    expansion = None
    if (
        current_total is not None
        and previous_total is not None
        and previous_total > 0
    ):
        expansion = (current_total / previous_total - Decimal("1")) * 100
    return TurnoverExpansion(
        trade_date=trade_date,
        asof=asof.astimezone(UTC),
        current_observed_instruments=current_count,
        matched_previous_bars=matched_count,
        matched_turnover_instruments=turnover_count,
        turnover_coverage_pct=(
            turnover_count / current_count * 100 if current_count else None
        ),
        current_turnover=current_total,
        previous_turnover=previous_total,
        expansion_pct=expansion,
    )
