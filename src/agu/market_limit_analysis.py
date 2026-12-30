"""Point-in-time daily market price-limit classification and bounded coverage."""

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
    StreakObservation,
    calculate_limit_up_streaks,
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
    states: dict[str, LimitState]
    exchanges: dict[str, str]


def _evaluate_limit_report_from_cache(
    *,
    trade_date: date,
    asof: datetime,
    observed_count: int,
    bars: list[tuple],
    previous_closes: dict[tuple[str, date], Decimal],
    previous_by_exchange: dict[str, date | None],
    classification_map: dict[str, list[tuple]],
    rules_by_key: dict[tuple[str, str, str], list[PriceLimitRule]],
    sessions_by_exchange: dict[str, list[date]],
    session_index_by_exchange: dict[str, dict[date, int]],
) -> MarketLimitReport:
    observations: list[InstrumentLimitState] = []
    states: dict[str, LimitState] = {}
    exchanges: dict[str, str] = {}
    classified_count = 0
    for (
        instrument_id,
        open_price,
        high,
        low,
        close,
    ) in bars:
        candidates = classification_map.get(instrument_id, [])
        if not candidates:
            state = LimitState.UNKNOWN
            observations.append(InstrumentLimitState(instrument_id, state))
            states[instrument_id] = state
            continue

        latest_key = (candidates[0][5], candidates[0][8])
        latest = [row for row in candidates if (row[5], row[8]) == latest_key]
        if len(latest) != 1:
            state = LimitState.UNKNOWN
            observations.append(InstrumentLimitState(instrument_id, state))
            states[instrument_id] = state
            continue

        classification = latest[0]
        exchange, board, status, listing_date = (
            classification[1],
            classification[2],
            classification[3],
            classification[4],
        )
        exchanges[instrument_id] = exchange
        previous_date = previous_by_exchange.get(exchange)
        previous_close = (
            previous_closes.get((instrument_id, previous_date))
            if previous_date is not None
            else None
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
            td_idx = session_index_by_exchange.get(exchange, {}).get(trade_date)
            if td_idx is not None and sessions and sessions[0] <= listing_date:
                listing_session = (td_idx + 1) - bisect_left(sessions, listing_date)
        if previous_close is None:
            if rule is not None and (
                rule.limit_pct is None
                or (
                    rule.no_limit_first_sessions
                    and listing_session is not None
                    and listing_session <= rule.no_limit_first_sessions
                )
            ):
                result = None
                state = LimitState.NO_LIMIT
            else:
                result = None
                state = LimitState.UNKNOWN
        else:
            try:
                result = observe_daily_limit(
                    rule,
                    trade_date=trade_date,
                    listing_session=listing_session,
                    previous_close=previous_close,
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
        states[instrument_id] = state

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
        states=states,
        exchanges=exchanges,
    )


def _load_classification_map(
    connection, start_date: date, end_date: date, cutoff: datetime
) -> list[tuple]:
    return connection.execute(
        """
        SELECT instrument_id, exchange, board, security_status, listing_date,
               effective_from, effective_to, source, source_asof
        FROM instrument_classifications
        WHERE effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ?
          AND ingested_at <= ?
        ORDER BY instrument_id, effective_from DESC, source_asof DESC
        """,
        [end_date, start_date, cutoff, cutoff],
    ).fetchall()


def _load_rules_by_key(
    connection, start_date: date, end_date: date, cutoff: datetime
) -> dict[tuple[str, str, str], list[PriceLimitRule]]:
    rule_rows = connection.execute(
        """
        SELECT exchange, board, security_status, effective_from, effective_to,
               limit_pct, no_limit_first_sessions, tick_size, source, source_asof
        FROM price_limit_rules
        WHERE effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ?
          AND ingested_at <= ?
        """,
        [end_date, start_date, cutoff, cutoff],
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
    return rules_by_key


def calculate_market_limit_report(
    connection,
    trade_date: date,
    *,
    asof: datetime,
) -> MarketLimitReport:
    """Classify one session using bounded current/previous-day bar reads."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)

    classifications = _load_classification_map(connection, trade_date, trade_date, cutoff)
    classification_map: dict[str, list[tuple]] = {}
    for row in classifications:
        classification_map.setdefault(row[0], []).append(row)

    rules_by_key = _load_rules_by_key(connection, trade_date, trade_date, cutoff)

    calendar_rows = connection.execute(
        """
        SELECT exchange, trade_date, previous_trade_date
        FROM trade_calendar
        WHERE is_open AND trade_date <= ?
        ORDER BY exchange, trade_date
        """,
        [trade_date],
    ).fetchall()
    sessions_by_exchange: dict[str, list[date]] = {}
    session_index_by_exchange: dict[str, dict[date, int]] = {}
    previous_by_exchange: dict[str, date | None] = {}
    for exchange, session_date, prev_date in calendar_rows:
        lst = sessions_by_exchange.setdefault(exchange, [])
        session_index_by_exchange.setdefault(exchange, {})[session_date] = len(lst)
        lst.append(session_date)
        if session_date == trade_date:
            previous_by_exchange[exchange] = prev_date

    bars = connection.execute(
        """
        SELECT instrument_id, open, high, low, close
        FROM daily_bars
        WHERE trade_date = ? AND source_asof IS NOT NULL AND source_asof <= ?
        """,
        [trade_date, cutoff],
    ).fetchall()
    observed_count = len(bars)

    previous_dates = sorted(
        {value for value in previous_by_exchange.values() if value is not None}
    )
    previous_closes: dict[tuple[str, date], Decimal] = {}
    if previous_dates:
        placeholders = ", ".join("?" for _ in previous_dates)
        previous_rows = connection.execute(
            f"""
            SELECT instrument_id, trade_date, close
            FROM daily_bars
            WHERE trade_date IN ({placeholders})
              AND source_asof IS NOT NULL AND source_asof <= ?
            """,
            [*previous_dates, cutoff],
        ).fetchall()
        previous_closes = {
            (row[0], row[1]): Decimal(row[2]) for row in previous_rows
        }

    return _evaluate_limit_report_from_cache(
        trade_date=trade_date,
        asof=asof,
        observed_count=observed_count,
        bars=bars,
        previous_closes=previous_closes,
        previous_by_exchange=previous_by_exchange,
        classification_map=classification_map,
        rules_by_key=rules_by_key,
        sessions_by_exchange=sessions_by_exchange,
        session_index_by_exchange=session_index_by_exchange,
    )


@dataclass(frozen=True, slots=True)
class MarketLimitLadder:
    trade_date: date
    lookback_sessions: int
    classified_instruments: int
    streak_known_count: int
    streak_unknown_count: int
    first_board_count: int
    second_board_count: int
    third_board_count: int
    four_plus_board_count: int
    max_known_board_height: int | None
    promotion_sample_count: int
    promoted_count: int
    promotion_rate_pct: Decimal | None
    streak_coverage_pct: float | None


def calculate_market_limit_ladder(
    connection,
    trade_date: date,
    *,
    asof: datetime,
    lookback_sessions: int = 20,
    target_report: MarketLimitReport | None = None,
) -> MarketLimitLadder:
    """Calculate conservative board heights and first-to-second promotion statistics."""
    if not 2 <= lookback_sessions <= 60:
        raise ValueError("lookback_sessions must be between 2 and 60")
    current = target_report or calculate_market_limit_report(
        connection, trade_date, asof=asof
    )
    exchanges = sorted(set(current.exchanges.values()))
    sessions_by_exchange: dict[str, list[date]] = {exchange: [] for exchange in exchanges}
    if exchanges:
        placeholders = ", ".join("?" for _ in exchanges)
        rows = connection.execute(
            f"""
            SELECT exchange, trade_date
            FROM trade_calendar
            WHERE is_open AND trade_date <= ? AND exchange IN ({placeholders})
            ORDER BY exchange, trade_date
            """,
            [trade_date, *exchanges],
        ).fetchall()
        for exchange, session_date in rows:
            sessions_by_exchange[exchange].append(session_date)

    selected_sessions = {
        exchange: sessions[-lookback_sessions:]
        for exchange, sessions in sessions_by_exchange.items()
    }
    required_dates = sorted(
        {session for sessions in selected_sessions.values() for session in sessions}
    )
    reports_by_date = {trade_date: current}
    missing_dates = [d for d in required_dates if d not in reports_by_date]
    if missing_dates:
        cutoff = asof.astimezone(UTC).replace(tzinfo=None)
        min_d, max_d = missing_dates[0], missing_dates[-1]

        all_cal_rows = connection.execute(
            """
            SELECT exchange, trade_date, previous_trade_date
            FROM trade_calendar
            WHERE is_open AND trade_date <= ?
            ORDER BY exchange, trade_date
            """,
            [max_d],
        ).fetchall()
        full_sessions: dict[str, list[date]] = {}
        full_session_idx: dict[str, dict[date, int]] = {}
        prev_map_by_date: dict[date, dict[str, date | None]] = {}
        for exchange, session_date, prev_date in all_cal_rows:
            lst = full_sessions.setdefault(exchange, [])
            full_session_idx.setdefault(exchange, {})[session_date] = len(lst)
            lst.append(session_date)
            if min_d <= session_date <= max_d:
                prev_map_by_date.setdefault(session_date, {})[exchange] = prev_date

        all_prev_dates = {
            p
            for pm in prev_map_by_date.values()
            for p in pm.values()
            if p is not None
        }
        bar_dates = sorted(set(missing_dates) | all_prev_dates)
        placeholders = ", ".join("?" for _ in bar_dates)
        bar_rows = connection.execute(
            f"""
            SELECT trade_date, instrument_id, open, high, low, close
            FROM daily_bars
            WHERE trade_date IN ({placeholders})
              AND source_asof IS NOT NULL AND source_asof <= ?
            """,
            [*bar_dates, cutoff],
        ).fetchall()
        bars_by_date: dict[date, list[tuple]] = {}
        closes_by_key: dict[tuple[str, date], Decimal] = {}
        for td_val, inst_id, op, hi, lo, cl in bar_rows:
            bars_by_date.setdefault(td_val, []).append((inst_id, op, hi, lo, cl))
            closes_by_key[(inst_id, td_val)] = Decimal(cl)

        cls_rows = _load_classification_map(connection, min_d, max_d, cutoff)
        rules_by_key = _load_rules_by_key(connection, min_d, max_d, cutoff)

        cls_by_date_needed = missing_dates
        # Group classifications once per instrument for fast per-date filtering.
        cls_by_inst_all: dict[str, list[tuple]] = {}
        for row in cls_rows:
            cls_by_inst_all.setdefault(row[0], []).append(row)

        for session_date in cls_by_date_needed:
            cls_map: dict[str, list[tuple]] = {}
            for inst_id, c_list in cls_by_inst_all.items():
                matched = [
                    r for r in c_list
                    if r[5] <= session_date and (r[6] is None or r[6] >= session_date)
                ]
                if matched:
                    cls_map[inst_id] = matched
            day_bars = bars_by_date.get(session_date, [])
            reports_by_date[session_date] = _evaluate_limit_report_from_cache(
                trade_date=session_date,
                asof=asof,
                observed_count=len(day_bars),
                bars=day_bars,
                previous_closes=closes_by_key,
                previous_by_exchange=prev_map_by_date.get(session_date, {}),
                classification_map=cls_map,
                rules_by_key=rules_by_key,
                sessions_by_exchange=full_sessions,
                session_index_by_exchange=full_session_idx,
            )

    streak_known = 0
    streak_unknown = 0
    first_board = 0
    second_board = 0
    third_board = 0
    four_plus = 0
    max_height = 0
    promotion_sample = 0
    promoted = 0

    for instrument_id, exchange in current.exchanges.items():
        dates = selected_sessions.get(exchange, [])
        if trade_date not in dates:
            streak_unknown += 1
            continue
        history = [
            StreakObservation(date.min, LimitState.UNKNOWN),
            *[
                StreakObservation(
                    session_date,
                    reports_by_date[session_date].states.get(
                        instrument_id, LimitState.UNKNOWN
                    ),
                )
                for session_date in dates
            ],
        ]
        streaks = calculate_limit_up_streaks(history)
        current_streak = streaks.get(trade_date)
        current_state = current.states.get(instrument_id, LimitState.UNKNOWN)
        if current_streak is None:
            streak_unknown += 1
        else:
            streak_known += 1
            max_height = max(max_height, current_streak)
            if current_streak == 1:
                first_board += 1
            elif current_streak == 2:
                second_board += 1
            elif current_streak == 3:
                third_board += 1
            elif current_streak >= 4:
                four_plus += 1

        previous_streak = (
            streaks.get(dates[-2]) if len(dates) >= 2 else None
        )
        if previous_streak == 1 and current_state != LimitState.UNKNOWN:
            promotion_sample += 1
            if current_state in {
                LimitState.LIMIT_UP,
                LimitState.ONE_WORD_LIMIT_UP,
            }:
                promoted += 1

    total = len(current.exchanges)
    return MarketLimitLadder(
        trade_date=trade_date,
        lookback_sessions=lookback_sessions,
        classified_instruments=total,
        streak_known_count=streak_known,
        streak_unknown_count=streak_unknown,
        first_board_count=first_board,
        second_board_count=second_board,
        third_board_count=third_board,
        four_plus_board_count=four_plus,
        max_known_board_height=max_height if streak_known else None,
        promotion_sample_count=promotion_sample,
        promoted_count=promoted,
        promotion_rate_pct=(
            Decimal(promoted) / Decimal(promotion_sample) * 100
            if promotion_sample
            else None
        ),
        streak_coverage_pct=(streak_known / total * 100) if total else None,
    )
