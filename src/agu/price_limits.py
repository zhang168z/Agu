"""Point-in-time A-share price-limit rules and daily-bar observations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum


class LimitState(StrEnum):
    NO_LIMIT = "no_limit"
    LIMIT_UP = "limit_up"
    ONE_WORD_LIMIT_UP = "one_word_limit_up"
    TOUCHED_UP_UNSEALED = "touched_up_unsealed"
    LIMIT_DOWN = "limit_down"
    ONE_WORD_LIMIT_DOWN = "one_word_limit_down"
    TOUCHED_DOWN_UNSEALED = "touched_down_unsealed"
    NORMAL = "normal"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class PriceLimitRule:
    exchange: str
    board: str
    security_status: str
    effective_from: date
    effective_to: date | None
    limit_pct: Decimal | None
    no_limit_first_sessions: int
    tick_size: Decimal
    source: str
    source_asof: datetime

    def __post_init__(self) -> None:
        if not self.exchange.strip() or not self.board.strip() or not self.security_status.strip():
            raise ValueError("exchange, board and security_status are required")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must not precede effective_from")
        if self.limit_pct is not None and not (
            Decimal("0") < self.limit_pct < Decimal("1")
        ):
            raise ValueError("limit_pct must be between 0 and 1")
        if self.no_limit_first_sessions < 0 or self.tick_size <= 0:
            raise ValueError("invalid no-limit session count or tick size")
        if not self.source.strip() or self.source_asof.tzinfo is None:
            raise ValueError("source and timezone-aware source_asof are required")


@dataclass(frozen=True, slots=True)
class LimitObservation:
    state: LimitState
    upper_price: Decimal | None
    lower_price: Decimal | None
    close_return_pct: Decimal | None
    rule_source: str | None


def _round_to_tick(price: Decimal, tick: Decimal) -> Decimal:
    units = (price / tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return (units * tick).quantize(tick)


def select_rule(
    rules: list[PriceLimitRule],
    *,
    exchange: str,
    board: str,
    security_status: str,
    trade_date: date,
    asof: datetime,
) -> PriceLimitRule | None:
    """Select the latest rule available at decision time; ambiguous rules fail closed."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC)
    eligible = [
        rule
        for rule in rules
        if rule.exchange == exchange
        and rule.board == board
        and rule.security_status == security_status
        and rule.effective_from <= trade_date
        and (rule.effective_to is None or trade_date <= rule.effective_to)
        and rule.source_asof.astimezone(UTC) <= cutoff
    ]
    if not eligible:
        return None
    latest = max(rule.source_asof.astimezone(UTC) for rule in eligible)
    selected = [
        rule for rule in eligible if rule.source_asof.astimezone(UTC) == latest
    ]
    if len(selected) != 1:
        raise ValueError("ambiguous price-limit rules at requested asof")
    return selected[0]


def observe_daily_limit(
    rule: PriceLimitRule | None,
    *,
    trade_date: date,
    listing_session: int | None,
    previous_close: Decimal,
    open_price: Decimal,
    high: Decimal,
    low: Decimal,
    close: Decimal,
) -> LimitObservation:
    """Classify only facts provable from daily OHLC; missing inputs remain unknown."""
    prices = (previous_close, open_price, high, low, close)
    if (
        any(price <= 0 for price in prices)
        or high < max(open_price, close, low)
        or low > min(open_price, close, high)
    ):
        raise ValueError("invalid previous close or OHLC values")
    if rule is None or trade_date < rule.effective_from or (
        rule.effective_to is not None and trade_date > rule.effective_to
    ):
        return LimitObservation(LimitState.UNKNOWN, None, None, None, None)
    if rule.no_limit_first_sessions and listing_session is None:
        return LimitObservation(LimitState.UNKNOWN, None, None, None, rule.source)
    if listing_session is not None and listing_session < 1:
        raise ValueError("listing_session must be >= 1")
    if rule.no_limit_first_sessions and listing_session <= rule.no_limit_first_sessions:
        return LimitObservation(LimitState.NO_LIMIT, None, None, None, rule.source)
    if rule.limit_pct is None:
        return LimitObservation(LimitState.NO_LIMIT, None, None, None, rule.source)

    upper = _round_to_tick(
        previous_close * (Decimal("1") + rule.limit_pct), rule.tick_size
    )
    lower = _round_to_tick(
        previous_close * (Decimal("1") - rule.limit_pct), rule.tick_size
    )
    if close == upper:
        state = (
            LimitState.ONE_WORD_LIMIT_UP
            if open_price == high == low == close
            else LimitState.LIMIT_UP
        )
    elif high >= upper:
        state = LimitState.TOUCHED_UP_UNSEALED
    elif close == lower:
        state = (
            LimitState.ONE_WORD_LIMIT_DOWN
            if open_price == high == low == close
            else LimitState.LIMIT_DOWN
        )
    elif low <= lower:
        state = LimitState.TOUCHED_DOWN_UNSEALED
    else:
        state = LimitState.NORMAL
    close_return = (close / previous_close - Decimal("1")) * Decimal("100")
    return LimitObservation(state, upper, lower, close_return, rule.source)


@dataclass(frozen=True, slots=True)
class StreakObservation:
    trade_date: date
    state: LimitState


def calculate_limit_up_streaks(
    observations: list[StreakObservation],
) -> dict[date, int | None]:
    """Count consecutive sessions; unknown observations break certainty."""
    ordered = sorted(observations, key=lambda item: item.trade_date)
    if len({item.trade_date for item in ordered}) != len(ordered):
        raise ValueError("duplicate trade_date in streak observations")
    result: dict[date, int | None] = {}
    streak = 0
    known = True
    for item in ordered:
        if item.state == LimitState.UNKNOWN:
            known = False
            streak = 0
            result[item.trade_date] = None
        elif item.state in {LimitState.LIMIT_UP, LimitState.ONE_WORD_LIMIT_UP}:
            if known:
                streak += 1
                result[item.trade_date] = streak
            else:
                result[item.trade_date] = None
        else:
            known = True
            streak = 0
            result[item.trade_date] = 0
    return result


def persist_price_limit_rules(connection, rules: list[PriceLimitRule]) -> int:
    """Append immutable source-attributed rules; identical imports are idempotent."""
    if not rules:
        return 0
    rows = [
        (
            rule.exchange,
            rule.board,
            rule.security_status,
            rule.effective_from,
            rule.effective_to,
            rule.limit_pct,
            rule.no_limit_first_sessions,
            rule.tick_size,
            rule.source,
            rule.source_asof.astimezone(UTC).replace(tzinfo=None),
        )
        for rule in rules
    ]
    connection.execute("BEGIN TRANSACTION")
    try:
        before = connection.execute(
            "SELECT COUNT(*) FROM price_limit_rules"
        ).fetchone()[0]
        connection.executemany(
            """
            INSERT INTO price_limit_rules
                (exchange, board, security_status, effective_from, effective_to,
                 limit_pct, no_limit_first_sessions, tick_size, source, source_asof)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            rows,
        )
        after = connection.execute(
            "SELECT COUNT(*) FROM price_limit_rules"
        ).fetchone()[0]
        connection.execute("COMMIT")
        return int(after - before)
    except Exception:
        connection.execute("ROLLBACK")
        raise


def load_price_limit_rules(
    connection,
    *,
    exchange: str,
    board: str,
    security_status: str,
    trade_date: date,
    asof: datetime,
) -> list[PriceLimitRule]:
    """Load matching immutable rule versions available by the requested cutoff."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    rows = connection.execute(
        """
        SELECT exchange, board, security_status, effective_from, effective_to,
               limit_pct, no_limit_first_sessions, tick_size, source, source_asof
        FROM price_limit_rules
        WHERE exchange = ? AND board = ? AND security_status = ?
          AND effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ?
        ORDER BY source_asof
        """,
        [exchange, board, security_status, trade_date, trade_date, cutoff],
    ).fetchall()
    return [
        PriceLimitRule(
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
        for row in rows
    ]
