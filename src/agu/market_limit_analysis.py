"""Point-in-time daily market price-limit classification and coverage."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from agu.market_limits import (
    InstrumentLimitState,
    MarketLimitSummary,
    summarize_market_limits,
)
from agu.price_limits import (
    LimitState,
    PriceLimitRule,
    observe_daily_limit,
    select_rule,
)


@dataclass(frozen=True, slots=True)
class MarketLimitReport:
    trade_date: date
    asof: datetime
    observed_count: int
    classified_count: int
    unknown_count: int
    summary: MarketLimitSummary


def calculate_market_limit_report(
    connection,
    trade_date: date,
    *,
    asof: datetime,
) -> MarketLimitReport:
    """Classify available daily bars using only rules/classifications known by asof."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    observed_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM daily_bars WHERE trade_date = ?", [trade_date]
        ).fetchone()[0]
    )

    bars = connection.execute(
        """
        WITH eligible AS (
            SELECT instrument_id, trade_date, open, high, low, close, source_asof,
                   LAG(close) OVER (
                       PARTITION BY instrument_id ORDER BY trade_date
                   ) AS previous_close
            FROM daily_bars
            WHERE trade_date <= ? AND source_asof IS NOT NULL AND source_asof <= ?
        )
        SELECT instrument_id, open, high, low, close, previous_close
        FROM eligible
        WHERE trade_date = ?
        """,
        [trade_date, cutoff, trade_date],
    ).fetchall()

    classifications = connection.execute(
        """
        SELECT instrument_id, exchange, board, security_status, listing_date,
               effective_from, effective_to, source, source_asof
        FROM instrument_classifications
        WHERE effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ?
        ORDER BY instrument_id, source_asof DESC
        """,
        [trade_date, trade_date, cutoff],
    ).fetchall()
    classification_map: dict[str, list[tuple]] = {}
    for row in classifications:
        classification_map.setdefault(row[0], []).append(row)

    rule_rows = connection.execute(
        """
        SELECT exchange, board, security_status, effective_from, effective_to,
               limit_pct, no_limit_first_sessions, tick_size, source, source_asof
        FROM price_limit_rules
        WHERE effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ?
        """,
        [trade_date, trade_date, cutoff],
    ).fetchall()
    rules_by_key: dict[tuple[str, str, str], list[PriceLimitRule]] = {}
    for row in rule_rows:
        rule = PriceLimitRule(
            exchange=row[0],
            board=row[1],
            security_status=row[2],
            effective_from=row[3],
            effective_to=row[4],
            limit_pct=None if row[5] is None else Decimal(row[5]),
            no_limit_first_sessions=row[6],
            tick_size=Decimal(row[7]),
            source=row[8],
            source_asof=row[9].replace(tzinfo=UTC),
        )
        rules_by_key.setdefault((row[0], row[1], row[2]), []).append(rule)

    calendar_rows = connection.execute(
        """
        SELECT exchange, trade_date
        FROM trade_calendar
        WHERE is_open AND trade_date <= ?
        ORDER BY exchange, trade_date
        """,
        [trade_date],
    ).fetchall()
    sessions_by_exchange: dict[str, list[date]] = {}
    for exchange, session_date in calendar_rows:
        sessions_by_exchange.setdefault(exchange, []).append(session_date)

    observations: list[InstrumentLimitState] = []
    classified_count = 0
    for instrument_id, open_price, high, low, close, previous_close in bars:
        candidates = classification_map.get(instrument_id, [])
        if not candidates or previous_close is None:
            observations.append(InstrumentLimitState(instrument_id, LimitState.UNKNOWN))
            continue
        latest_asof = candidates[0][8]
        latest = [row for row in candidates if row[8] == latest_asof]
        if len(latest) != 1:
            observations.append(InstrumentLimitState(instrument_id, LimitState.UNKNOWN))
            continue

        classification = latest[0]
        exchange, board, status, listing_date = (
            classification[1],
            classification[2],
            classification[3],
            classification[4],
        )
        try:
            rule = select_rule(
                rules_by_key.get((exchange, board, status), []),
                exchange=exchange,
                board=board,
                security_status=status,
                trade_date=trade_date,
                asof=asof,
            )
        except ValueError:
            rule = None

        listing_session = None
        if listing_date is not None:
            sessions = sessions_by_exchange.get(exchange, [])
            if sessions and sessions[0] <= listing_date and trade_date in sessions:
                listing_session = (
                    bisect_right(sessions, trade_date)
                    - bisect_left(sessions, listing_date)
                )
        try:
            result = observe_daily_limit(
                rule,
                trade_date=trade_date,
                listing_session=listing_session,
                previous_close=Decimal(previous_close),
                open_price=Decimal(open_price),
                high=Decimal(high),
                low=Decimal(low),
                close=Decimal(close),
            )
        except ValueError:
            result = None
        state = LimitState.UNKNOWN if result is None else result.state
        if state != LimitState.UNKNOWN:
            classified_count += 1
        observations.append(InstrumentLimitState(instrument_id, state))

    summary = summarize_market_limits(observations)
    missing = max(0, observed_count - len(observations))
    if missing:
        observations.extend(
            InstrumentLimitState(f"__missing_{index}", LimitState.UNKNOWN)
            for index in range(missing)
        )
        summary = summarize_market_limits(observations)

    return MarketLimitReport(
        trade_date=trade_date,
        asof=asof.astimezone(UTC),
        observed_count=observed_count,
        classified_count=classified_count,
        unknown_count=summary.unknown_count,
        summary=summary,
    )
from agu.market_limits import (
    InstrumentLimitState,
    MarketLimitSummary,
    summarize_market_limits,
)