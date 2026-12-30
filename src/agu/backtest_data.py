"""Version-aware loader for daily execution bars used by the backtest runner.

Realized OHLCV bars are selected by the explicit dataset cutoff. Instrument master,
classification, price-limit rules, exchange calendars, and previous-close bars are
selected using each execution session's 09:00 Asia/Shanghai cutoff. Strategy
signals must still be generated from their own event-date point-in-time snapshots.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from agu.execution import DailyExecutionBar
from agu.instrument_status import classify_instrument_status
from agu.price_limits import (
    LimitState,
    PriceLimitRule,
    observe_daily_limit,
    select_rule,
)

MAX_EXECUTION_INSTRUMENTS = 1000
MAX_EXECUTION_SESSIONS = 250


@dataclass(frozen=True, slots=True)
class ExecutionMarketData:
    asof: datetime
    sessions: tuple[date, ...]
    bars_by_date: dict[date, dict[str, DailyExecutionBar]]
    requested_instruments: int
    master_available_instruments: int
    missing_master_count: int
    ambiguous_master_count: int
    not_yet_listed_count: int
    delisted_count: int
    inactive_status_count: int
    unknown_listing_date_count: int
    missing_bar_count: int
    ambiguous_bar_count: int
    missing_classification_count: int
    ambiguous_classification_count: int
    listing_date_conflict_count: int
    missing_previous_close_count: int
    missing_price_rule_count: int
    ambiguous_price_rule_count: int
    invalid_bar_count: int
    unknown_limit_count: int
    limitations: tuple[str, ...]
    missing_master_session_count: int = 0
    ambiguous_master_session_count: int = 0

    @property
    def warnings(self) -> tuple[str, ...]:
        checks = (
            ("missing_master", self.missing_master_count),
            ("ambiguous_master", self.ambiguous_master_count),
            ("missing_master_sessions", self.missing_master_session_count),
            ("ambiguous_master_sessions", self.ambiguous_master_session_count),
            ("not_yet_listed", self.not_yet_listed_count),
            ("delisted", self.delisted_count),
            ("inactive_status", self.inactive_status_count),
            ("unknown_listing_date", self.unknown_listing_date_count),
            ("missing_bars", self.missing_bar_count),
            ("ambiguous_bars", self.ambiguous_bar_count),
            ("missing_classifications", self.missing_classification_count),
            ("ambiguous_classifications", self.ambiguous_classification_count),
            ("listing_date_conflicts", self.listing_date_conflict_count),
            ("missing_previous_closes", self.missing_previous_close_count),
            ("missing_price_rules", self.missing_price_rule_count),
            ("ambiguous_price_rules", self.ambiguous_price_rule_count),
            ("invalid_bars", self.invalid_bar_count),
            ("unknown_limit_states", self.unknown_limit_count),
        )
        return tuple(f"{label}:{count}" for label, count in checks if count)


def _session_preopen_cutoff(trade_date: date) -> datetime:
    """Return the 09:00 Asia/Shanghai cutoff as a naive UTC timestamp."""
    return datetime.combine(trade_date, time(1))


def _select_master_version(
    rows: list[tuple],
    *,
    asof: datetime,
) -> tuple[tuple | None, bool]:
    eligible = [
        row for row in rows if row[4] <= asof and row[5] <= asof
    ]
    if not eligible:
        return None, False
    latest_key = max((row[4], row[5]) for row in eligible)
    latest = [row for row in eligible if (row[4], row[5]) == latest_key]
    if len({row[6] for row in latest}) != 1:
        return None, True
    return sorted(latest, key=lambda row: row[6])[0], False


def _select_classification(
    rows: list[tuple],
    *,
    trade_date: date,
    asof: datetime,
) -> tuple[tuple | None, bool]:
    eligible = [
        row
        for row in rows
        if row[5] <= trade_date
        and (row[6] is None or row[6] >= trade_date)
        and row[8] <= asof
        and row[9] <= asof
    ]
    if not eligible:
        return None, False
    latest_key = max((row[5], row[8], row[9]) for row in eligible)
    latest = [row for row in eligible if (row[5], row[8], row[9]) == latest_key]
    variants = {
        (row[1], row[2], row[3], row[4], row[6])
        for row in latest
    }
    if len(variants) != 1:
        return None, True
    return sorted(latest, key=lambda row: row[7])[0], False


def load_execution_market_data(
    connection,
    instrument_ids: Sequence[str],
    *,
    start_date: date,
    end_date: date,
    asof: datetime,
) -> ExecutionMarketData:
    """Load bounded execution bars and price-limit states for an explicit universe.

    Realized OHLCV bars use the dataset cutoff, while master, classification,
    rule, calendar, and previous-close references use each session's 09:00
    Asia/Shanghai cutoff. Strategy signals must still be generated separately
    from their own event-date point-in-time snapshots.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    normalized_ids = tuple(dict.fromkeys(instrument_ids))
    if not normalized_ids or any(not item.strip() for item in normalized_ids):
        raise ValueError("instrument_ids must contain non-empty identifiers")
    if len(normalized_ids) > MAX_EXECUTION_INSTRUMENTS:
        raise ValueError(
            f"execution data is limited to {MAX_EXECUTION_INSTRUMENTS} instruments per run"
        )
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)

    master_rows = connection.execute(
        """
        SELECT instrument_id,
               exchange,
               list_date,
               delist_date,
               source_asof,
               ingested_at,
               payload_hash,
               status
        FROM instrument_master_versions
        WHERE instrument_id IN (SELECT UNNEST(?))
          AND instrument_type = 'stock'
          AND source_asof <= ? AND ingested_at <= ?
        ORDER BY instrument_id, source_asof, ingested_at, payload_hash
        """,
        [list(normalized_ids), cutoff, cutoff],
    ).fetchall()
    master_history_by_id: dict[str, list[tuple]] = {}
    for row in master_rows:
        master_history_by_id.setdefault(row[0], []).append(row)
    master_by_id: dict[str, tuple] = {}
    ambiguous_master_count = 0
    for instrument_id, rows in master_history_by_id.items():
        selected, ambiguous = _select_master_version(rows, asof=cutoff)
        if ambiguous:
            ambiguous_master_count += 1
        elif selected is not None:
            master_by_id[instrument_id] = selected
    missing_master_count = len(normalized_ids) - len(master_history_by_id)
    if not master_history_by_id:
        raise LookupError("no instrument-master history is available")

    exchanges = sorted(
        {row[1] for rows in master_history_by_id.values() for row in rows}
    )
    calendar_rows = connection.execute(
        """
        WITH candidate_sessions AS (
            SELECT DISTINCT
                   exchange,
                   trade_date,
                   CAST(trade_date AS TIMESTAMP) + INTERVAL '1 hour'
                       AS preopen_cutoff
            FROM trade_calendar_versions
            WHERE exchange IN (SELECT UNNEST(?))
              AND trade_date BETWEEN ? AND ?
              AND source_asof <= ? AND ingested_at <= ?
        ),
        ranked AS (
            SELECT c.exchange,
                   c.trade_date,
                   c.is_open,
                   c.previous_trade_date,
                   COUNT(DISTINCT c.payload_hash) OVER (
                       PARTITION BY c.exchange, c.trade_date, c.source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY c.exchange, c.trade_date
                       ORDER BY c.source_asof DESC, c.ingested_at DESC, c.payload_hash
                   ) AS version_rank
            FROM trade_calendar_versions c
            JOIN candidate_sessions s
              ON s.exchange = c.exchange AND s.trade_date = c.trade_date
            WHERE c.source_asof <= s.preopen_cutoff
              AND c.ingested_at <= s.preopen_cutoff
        )
        SELECT s.exchange,
               s.trade_date,
               r.is_open,
               r.previous_trade_date,
               r.payload_variants
        FROM candidate_sessions s
        LEFT JOIN ranked r
          ON r.exchange = s.exchange
         AND r.trade_date = s.trade_date
         AND r.version_rank = 1
        ORDER BY s.exchange, s.trade_date
        """,
        [exchanges, start_date - timedelta(days=30), end_date, cutoff, cutoff],
    ).fetchall()

    calendar_by_exchange_date = {
        (row[0], row[1]): row for row in calendar_rows
    }
    missing_calendar = [row for row in calendar_rows if row[2] is None]
    if missing_calendar:
        raise LookupError(
            "one or more exchange calendar rows were not available by session pre-open"
        )
    ambiguous_calendar = [
        row for row in calendar_rows if row[4] is None or int(row[4]) != 1
    ]
    if ambiguous_calendar:
        raise LookupError("ambiguous point-in-time exchange calendar snapshots")

    sessions_by_exchange: dict[str, list[date]] = {
        exchange: [
            row[1]
            for row in calendar_rows
            if row[0] == exchange and row[2] and int(row[4]) == 1
        ]
        for exchange in exchanges
    }
    session_sets = {
        tuple(
            session
            for session in exchange_sessions
            if start_date <= session <= end_date
        )
        for exchange_sessions in sessions_by_exchange.values()
    }
    if not session_sets or any(not sessions for sessions in session_sets):
        raise LookupError("no complete open-session calendar in requested date range")
    if len(session_sets) != 1:
        raise LookupError("selected exchanges do not share the same open-session dates")
    sessions = next(iter(session_sets))
    if len(sessions) > MAX_EXECUTION_SESSIONS:
        raise ValueError(
            f"execution data is limited to {MAX_EXECUTION_SESSIONS} sessions per run"
        )
    for exchange in exchanges:
        open_rows = [
            row
            for row in calendar_rows
            if row[0] == exchange and row[2] and int(row[4]) == 1
        ]
        for previous, current in zip(open_rows, open_rows[1:], strict=False):
            if current[3] != previous[1]:
                raise LookupError(
                    f"calendar continuity gap for {exchange} before {current[1]}"
                )

    event_master_by_session: dict[tuple[str, date], tuple] = {}
    listing_date_conflict_count = 0
    missing_master_session_count = 0
    ambiguous_master_session_count = 0
    for instrument_id in normalized_ids:
        history = master_history_by_id.get(instrument_id, [])
        for session in sessions:
            event_cutoff = _session_preopen_cutoff(session)
            selected, ambiguous = _select_master_version(
                history,
                asof=event_cutoff,
            )
            if ambiguous:
                ambiguous_master_session_count += 1
            elif selected is None:
                missing_master_session_count += 1
            else:
                if (selected[1], session) not in calendar_by_exchange_date:
                    raise LookupError(
                        "event-time instrument master references a missing "
                        f"calendar for {selected[1]} on {session}"
                    )
                event_master_by_session[(instrument_id, session)] = selected

    for instrument_id in normalized_ids:
        first_session_master = event_master_by_session.get(
            (instrument_id, sessions[0])
        )
        if (
            first_session_master is not None
            and first_session_master[2] is not None
            and first_session_master[2] > sessions[0]
        ):
            listing_date_conflict_count += 1

    needed_dates = set(sessions)
    for exchange in exchanges:
        for session_date in sessions:
            calendar_row = calendar_by_exchange_date.get((exchange, session_date))
            if calendar_row is None or int(calendar_row[4]) != 1:
                raise LookupError(
                    f"missing or ambiguous calendar for {exchange} on {session_date}"
                )

    bar_rows = connection.execute(
        """
        WITH ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM daily_bar_versions
            WHERE instrument_id IN (SELECT UNNEST(?))
              AND trade_date IN (SELECT UNNEST(?))
              AND source_asof <= ? AND ingested_at <= ?
        )
        SELECT instrument_id, trade_date, open, high, low, close, volume,
               payload_variants
        FROM ranked
        WHERE version_rank = 1
        """,
        [list(normalized_ids), sorted(needed_dates), cutoff, cutoff],
    ).fetchall()
    bars: dict[tuple[str, date], tuple] = {}
    ambiguous_bars: set[tuple[str, date]] = set()
    for row in bar_rows:
        key = (row[0], row[1])
        if int(row[7]) != 1:
            ambiguous_bars.add(key)
        else:
            bars[key] = row

    previous_instrument_ids: list[str] = []
    previous_execution_dates: list[date] = []
    previous_trade_dates: list[date] = []
    for instrument_id in normalized_ids:
        for session in sessions:
            if (instrument_id, session) not in event_master_by_session:
                continue
            master = event_master_by_session[(instrument_id, session)]
            calendar_row = calendar_by_exchange_date[(master[1], session)]
            previous_date = calendar_row[3]
            if previous_date is None:
                continue
            previous_instrument_ids.append(instrument_id)
            previous_execution_dates.append(session)
            previous_trade_dates.append(previous_date)

    previous_close_rows = []
    if previous_instrument_ids:
        previous_close_rows = connection.execute(
            """
            WITH requested_previous_raw AS (
                SELECT UNNEST(?) AS instrument_id,
                       UNNEST(?) AS execution_date,
                       UNNEST(?) AS previous_trade_date
            ),
            requested_previous AS (
                SELECT *,
                       CAST(execution_date AS TIMESTAMP) + INTERVAL '1 hour'
                           AS preopen_cutoff
                FROM requested_previous_raw
                WHERE previous_trade_date IS NOT NULL
            ),
            ranked AS (
                SELECT r.instrument_id,
                       r.execution_date,
                       b.close,
                       COUNT(DISTINCT b.payload_hash) OVER (
                           PARTITION BY r.instrument_id, r.execution_date, b.source_asof
                       ) AS payload_variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY r.instrument_id, r.execution_date
                           ORDER BY b.source_asof DESC, b.ingested_at DESC, b.payload_hash
                       ) AS version_rank
                FROM requested_previous r
                JOIN daily_bar_versions b
                  ON b.instrument_id = r.instrument_id
                 AND b.trade_date = r.previous_trade_date
                WHERE b.source_asof <= r.preopen_cutoff
                  AND b.ingested_at <= r.preopen_cutoff
            )
            SELECT instrument_id, execution_date, close, payload_variants
            FROM ranked
            WHERE version_rank = 1
            """,
            [
                previous_instrument_ids,
                previous_execution_dates,
                previous_trade_dates,
            ],
        ).fetchall()
    previous_closes: dict[tuple[str, date], Decimal] = {}
    ambiguous_previous_closes: set[tuple[str, date]] = set()
    for row in previous_close_rows:
        key = (row[0], row[1])
        if int(row[3]) != 1:
            ambiguous_previous_closes.add(key)
        else:
            previous_closes[key] = Decimal(row[2])

    classification_rows = connection.execute(
        """
        SELECT instrument_id, exchange, board, security_status, listing_date,
               effective_from, effective_to, source, source_asof, ingested_at
        FROM instrument_classifications
        WHERE instrument_id IN (SELECT UNNEST(?))
          AND effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ? AND ingested_at <= ?
        ORDER BY instrument_id, effective_from, source_asof, ingested_at, source
        """,
        [list(normalized_ids), end_date, start_date, cutoff, cutoff],
    ).fetchall()
    classifications_by_id: dict[str, list[tuple]] = {}
    for row in classification_rows:
        classifications_by_id.setdefault(row[0], []).append(row)

    rule_rows = connection.execute(
        """
        SELECT exchange, board, security_status, effective_from, effective_to,
               limit_pct, no_limit_first_sessions, tick_size, source, source_asof,
               ingested_at
        FROM price_limit_rules
        WHERE effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ? AND ingested_at <= ?
        ORDER BY exchange, board, security_status, source_asof
        """,
        [end_date, start_date, cutoff, cutoff],
    ).fetchall()
    rules_by_key: dict[tuple[str, str, str], list[tuple[PriceLimitRule, datetime]]] = {}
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
        rules_by_key.setdefault((row[0], row[1], row[2]), []).append(
            (rule, row[10])
        )

    bars_by_date: dict[date, dict[str, DailyExecutionBar]] = {
        session: {} for session in sessions
    }
    missing_bar_count = 0
    ambiguous_bar_count = 0
    missing_classification_count = 0
    ambiguous_classification_count = 0
    missing_previous_close_count = 0
    missing_price_rule_count = 0
    ambiguous_price_rule_count = 0
    invalid_bar_count = 0
    unknown_limit_count = 0
    not_yet_listed_count = 0
    delisted_count = 0
    inactive_status_count = 0
    unknown_listing_date_count = 0

    for trade_date in sessions:
        session_cutoff = _session_preopen_cutoff(trade_date)
        session_cutoff_aware = session_cutoff.replace(tzinfo=UTC)
        for instrument_id in normalized_ids:
            master = event_master_by_session.get((instrument_id, trade_date))
            if master is None:
                continue
            _, exchange, master_listing_date, delist_date = master[:4]
            if master_listing_date is not None and master_listing_date > trade_date:
                not_yet_listed_count += 1
                continue
            status_exclusion = classify_instrument_status(master[7])
            if status_exclusion == "delisted" or (
                delist_date is not None and delist_date < trade_date
            ):
                delisted_count += 1
                continue
            if status_exclusion == "inactive":
                inactive_status_count += 1
                continue

            key = (instrument_id, trade_date)
            if key in ambiguous_bars:
                ambiguous_bar_count += 1
                continue
            bar_row = bars.get(key)
            if bar_row is None:
                missing_bar_count += 1
                continue

            classification, classification_ambiguous = _select_classification(
                classifications_by_id.get(instrument_id, []),
                trade_date=trade_date,
                asof=session_cutoff,
            )
            if classification_ambiguous:
                ambiguous_classification_count += 1
            elif classification is None:
                missing_classification_count += 1

            listing_date = master_listing_date
            if classification is not None:
                if classification[1] != exchange:
                    classification = None
                    missing_classification_count += 1
                elif (
                    master_listing_date is not None
                    and classification[4] is not None
                    and master_listing_date != classification[4]
                ):
                    listing_date_conflict_count += 1
                    classification = None
                elif classification[4] is not None:
                    listing_date = classification[4]
            if listing_date is None:
                unknown_listing_date_count += 1
            elif listing_date > trade_date:
                not_yet_listed_count += 1
                continue

            previous_key = (instrument_id, trade_date)
            if previous_key in ambiguous_previous_closes:
                missing_previous_close_count += 1
                ambiguous_bar_count += 1
                previous_close = None
            else:
                previous_close = previous_closes.get(previous_key)
                if previous_close is None:
                    missing_previous_close_count += 1

            rule = None
            rule_ambiguous = False
            if classification is not None:
                try:
                    eligible_rule_pairs = [
                        item
                        for item in rules_by_key.get(
                            (exchange, classification[2], classification[3]), []
                        )
                        if item[1] <= session_cutoff
                        and item[0].source_asof.astimezone(UTC).replace(tzinfo=None)
                        <= session_cutoff
                    ]
                    if eligible_rule_pairs:
                        latest_rule_key = max(
                            (
                                item[0].source_asof.astimezone(UTC).replace(tzinfo=None),
                                item[1],
                            )
                            for item in eligible_rule_pairs
                        )
                        rule_candidates = [
                            item[0]
                            for item in eligible_rule_pairs
                            if (
                                item[0].source_asof.astimezone(UTC).replace(tzinfo=None),
                                item[1],
                            )
                            == latest_rule_key
                        ]
                    else:
                        rule_candidates = []
                    rule = select_rule(
                        rule_candidates,
                        exchange=exchange,
                        board=classification[2],
                        security_status=classification[3],
                        trade_date=trade_date,
                        asof=session_cutoff_aware,
                    )
                except ValueError:
                    rule_ambiguous = True
                    ambiguous_price_rule_count += 1
            if classification is not None and rule is None and not rule_ambiguous:
                missing_price_rule_count += 1

            limit_state = LimitState.UNKNOWN
            upper_limit = None
            lower_limit = None
            tick_size = Decimal("0.01")
            if rule is not None:
                tick_size = rule.tick_size
            if classification is not None and rule is not None:
                listing_session = None
                sessions_for_exchange = sessions_by_exchange[exchange]
                if (
                    listing_date is not None
                    and sessions_for_exchange
                    and sessions_for_exchange[0] <= listing_date
                ):
                    listing_session = (
                        bisect_right(sessions_for_exchange, trade_date)
                        - bisect_left(sessions_for_exchange, listing_date)
                    )
                if previous_close is None:
                    if (
                        rule.no_limit_first_sessions
                        and listing_session is not None
                        and listing_session <= rule.no_limit_first_sessions
                    ):
                        limit_state = LimitState.NO_LIMIT
                    elif rule.limit_pct is None:
                        limit_state = LimitState.NO_LIMIT
                else:
                    try:
                        observation = observe_daily_limit(
                            rule,
                            trade_date=trade_date,
                            listing_session=listing_session,
                            previous_close=previous_close,
                            open_price=Decimal(bar_row[2]),
                            high=Decimal(bar_row[3]),
                            low=Decimal(bar_row[4]),
                            close=Decimal(bar_row[5]),
                        )
                        limit_state = observation.state
                        upper_limit = observation.upper_price
                        lower_limit = observation.lower_price
                    except ValueError:
                        invalid_bar_count += 1
                        continue

            if limit_state == LimitState.UNKNOWN:
                unknown_limit_count += 1
            try:
                bars_by_date[trade_date][instrument_id] = DailyExecutionBar(
                    instrument_id=instrument_id,
                    trade_date=trade_date,
                    open_price=Decimal(bar_row[2]),
                    high=Decimal(bar_row[3]),
                    low=Decimal(bar_row[4]),
                    close=Decimal(bar_row[5]),
                    volume=int(bar_row[6]),
                    tick_size=tick_size,
                    limit_state=limit_state,
                    upper_limit=upper_limit,
                    lower_limit=lower_limit,
                    suspended=int(bar_row[6]) <= 0,
                )
            except ValueError:
                invalid_bar_count += 1

    return ExecutionMarketData(
        asof=asof.astimezone(UTC),
        sessions=sessions,
        bars_by_date=bars_by_date,
        requested_instruments=len(normalized_ids),
        master_available_instruments=len(master_by_id),
        missing_master_count=missing_master_count,
        ambiguous_master_count=ambiguous_master_count,
        not_yet_listed_count=not_yet_listed_count,
        delisted_count=delisted_count,
        inactive_status_count=inactive_status_count,
        unknown_listing_date_count=unknown_listing_date_count,
        missing_bar_count=missing_bar_count,
        ambiguous_bar_count=ambiguous_bar_count,
        missing_classification_count=missing_classification_count,
        ambiguous_classification_count=ambiguous_classification_count,
        listing_date_conflict_count=listing_date_conflict_count,
        missing_previous_close_count=missing_previous_close_count,
        missing_price_rule_count=missing_price_rule_count,
        ambiguous_price_rule_count=ambiguous_price_rule_count,
        invalid_bar_count=invalid_bar_count,
        unknown_limit_count=unknown_limit_count,
        limitations=(
            (
                "Execution bars are selected from the latest versions available by "
                "the supplied dataset cutoff."
            ),
            (
                "Realized OHLCV outcome bars are selected at the dataset cutoff; "
                "later corrections available by that cutoff may change historical "
                "bar values."
            ),
            (
                "Strategy signals must be generated separately from event-date "
                "point-in-time snapshots."
            ),
            (
                "Price-limit reference inputs (master, classification, rule, calendar, "
                "and previous close) are selected using each session's 09:00 "
                "Asia/Shanghai cutoff. Realized OHLCV bars remain selected at the "
                "dataset cutoff and may include later corrections."
            ),
            (
                "If listing-date history predates available calendar history, "
                "first-session limit rules remain unknown rather than guessed."
            ),
        ),
        missing_master_session_count=missing_master_session_count,
        ambiguous_master_session_count=ambiguous_master_session_count,
    )


def load_benchmark_closes(
    connection,
    index_id: str,
    *,
    start_date: date,
    end_date: date,
    asof: datetime,
    include_previous: bool = False,
) -> dict[date, Decimal]:
    """Load immutable index versions eligible at the requested point in time."""

    def eligible_query(date_predicate: str, *, descending: bool = False) -> str:
        order = "DESC" if descending else "ASC"
        return f"""
            WITH eligible AS (
                SELECT
                    trade_date,
                    close,
                    source_asof,
                    ingested_at,
                    source,
                    payload_hash,
                    COUNT(DISTINCT payload_hash) OVER (
                        PARTITION BY trade_date, source_asof
                    ) AS payload_variants,
                    ROW_NUMBER() OVER (
                        PARTITION BY trade_date
                        ORDER BY source_asof DESC, ingested_at DESC, source, payload_hash
                    ) AS version_rank
                FROM index_daily_bar_versions
                WHERE index_id = ?
                  AND {date_predicate}
                  AND source_asof <= ?
                  AND ingested_at <= ?
            )
            SELECT trade_date, close, payload_variants
            FROM eligible
            WHERE version_rank = 1
            ORDER BY trade_date {order}
        """

    normalized_id = index_id.strip()
    if not normalized_id or len(normalized_id) > 32:
        raise ValueError("benchmark_index_id must contain 1 to 32 characters")
    if start_date > end_date:
        raise ValueError("benchmark start_date must not be after end_date")
    if asof.tzinfo is None:
        raise ValueError("benchmark data_asof must be timezone-aware")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    rows = connection.execute(
        eligible_query("trade_date BETWEEN ? AND ?"),
        [normalized_id, start_date, end_date, cutoff, cutoff],
    ).fetchall()
    if include_previous:
        previous = connection.execute(
            eligible_query("trade_date < ?", descending=True) + " LIMIT 1",
            [normalized_id, start_date, cutoff, cutoff],
        ).fetchone()
        if previous is not None:
            rows.insert(0, previous)
    return {
        row[0]: Decimal(str(row[1]))
        for row in rows
        if row[2] == 1
    }
