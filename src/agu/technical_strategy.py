"""Point-in-time technical momentum with dynamic next-session portfolio entries.

Entry screens use information available before the next open. Risk exits are
confirmed after each close; later screens refill vacant slots on the next open.
"""
from __future__ import annotations  # noqa: I001

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR

from agu.backtest import (
    BacktestConfig,
    BacktestOrder,
    BacktestResult,
    run_backtest,
)
from agu.backtest_data import (
    ExecutionMarketData,
    MAX_EXECUTION_INSTRUMENTS,
    MAX_EXECUTION_SESSIONS,
    load_execution_market_data,
)
from agu.execution import OrderRequest, OrderSide
from agu.technical_screen import calculate_technical_screen


_CHINA_TZ = timezone(timedelta(hours=8))
_MAX_SIGNAL_SCREENS = 250
_DEFAULT_EXCLUDED_RISK_FLAGS = (
    "special_treatment_or_risk_status",
    "high_14_session_atr",
    "rsi_overbought",
)


@dataclass(frozen=True, slots=True)
class TechnicalMomentumConfig:
    max_positions: int = 10
    allocation_fraction: Decimal = Decimal("0.10")
    cash_buffer_fraction: Decimal = Decimal("0.05")
    minimum_score: int = 4
    signal_frequency_sessions: int = 5
    lookback_sessions: int = 120
    screen_limit: int = 200
    lot_size: int = 100
    exchanges: tuple[str, ...] = ("SH", "SZ", "BJ")
    excluded_risk_flags: tuple[str, ...] = _DEFAULT_EXCLUDED_RISK_FLAGS
    stop_loss_fraction: Decimal = Decimal("0.08")
    trailing_stop_fraction: Decimal = Decimal("0.15")
    max_holding_sessions: int = 60
    trend_exit_sessions: int = 20
    rebalance_every_screens: int = 4

    def __post_init__(self) -> None:
        if not 1 <= self.max_positions <= 50:
            raise ValueError("max_positions must be between 1 and 50")
        if not Decimal("0") < self.allocation_fraction <= Decimal("1"):
            raise ValueError("allocation_fraction must be greater than 0 and at most 1")
        if not Decimal("0") <= self.cash_buffer_fraction < Decimal("0.5"):
            raise ValueError("cash_buffer_fraction must be between 0 and 0.5")
        if self.allocation_fraction * self.max_positions > Decimal("1"):
            raise ValueError("max_positions times allocation_fraction cannot exceed 1")
        if not -5 <= self.minimum_score <= 10:
            raise ValueError("minimum_score must be between -5 and 10")
        if not 1 <= self.signal_frequency_sessions <= 60:
            raise ValueError("signal_frequency_sessions must be between 1 and 60")
        if not 60 <= self.lookback_sessions <= 250:
            raise ValueError("lookback_sessions must be between 60 and 250")
        if not 1 <= self.screen_limit <= 200:
            raise ValueError("screen_limit must be between 1 and 200")
        if self.lot_size <= 0:
            raise ValueError("lot_size must be positive")
        if not Decimal("0") < self.stop_loss_fraction < Decimal("1"):
            raise ValueError("stop_loss_fraction must be between 0 and 1")
        if not Decimal("0") < self.trailing_stop_fraction < Decimal("1"):
            raise ValueError("trailing_stop_fraction must be between 0 and 1")
        if not 1 <= self.max_holding_sessions <= 250:
            raise ValueError("max_holding_sessions must be between 1 and 250")
        if not 5 <= self.trend_exit_sessions <= 60:
            raise ValueError("trend_exit_sessions must be between 5 and 60")
        if not 1 <= self.rebalance_every_screens <= 20:
            raise ValueError("rebalance_every_screens must be between 1 and 20")
        normalized_exchanges = tuple(
            exchange.strip().upper() for exchange in self.exchanges
        )
        if not normalized_exchanges or len(set(normalized_exchanges)) != len(
            normalized_exchanges
        ):
            raise ValueError("exchanges must be non-empty and unique")
        if any(not exchange for exchange in normalized_exchanges):
            raise ValueError("exchange identifiers cannot be empty")
        object.__setattr__(self, "exchanges", normalized_exchanges)


@dataclass(frozen=True, slots=True)
class TechnicalSignalDecision:
    signal_date: date
    decision_asof: datetime
    execution_date: date
    instrument_id: str
    score: int
    reasons: tuple[str, ...]
    risk_flags: tuple[str, ...]
    reference_close: Decimal
    quantity: int


@dataclass(frozen=True, slots=True)
class TechnicalScreenAudit:
    trade_date: date
    decision_asof: datetime
    observed_instruments: int
    eligible_instruments: int
    universe_instruments: int
    classification_coverage_pct: float | None
    selected_orders: int
    excluded_by_reason: dict[str, int]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TechnicalSignalSchedule:
    orders: tuple[BacktestOrder, ...]
    decisions: tuple[TechnicalSignalDecision, ...]
    audits: tuple[TechnicalScreenAudit, ...]
    limitations: tuple[str, ...]
    entry_candidates: tuple[TechnicalSignalDecision, ...] = ()


@dataclass(frozen=True, slots=True)
class TechnicalStrategyBacktest:
    strategy_name: str
    strategy_config: TechnicalMomentumConfig
    signal_schedule: TechnicalSignalSchedule
    execution_data: ExecutionMarketData
    result: BacktestResult
    point_in_time_exit_bars: dict[date, dict[str, tuple[Decimal, Decimal]]]
    first_signal_date: date | None


def load_a_share_sessions(
    connection,
    *,
    start_date: date,
    end_date: date,
    asof: datetime,
    exchanges: Sequence[str] = ("SH", "SZ", "BJ"),
) -> tuple[date, ...]:
    """Load common sessions using the calendar version known at each pre-open cutoff."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    normalized_exchanges = tuple(
        dict.fromkeys(exchange.strip().upper() for exchange in exchanges)
    )
    if not normalized_exchanges or any(not item.strip() for item in normalized_exchanges):
        raise ValueError("exchanges must contain non-empty identifiers")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)

    placeholders = ", ".join("?" for _ in normalized_exchanges)
    rows = connection.execute(
        f"""
        WITH candidate_sessions AS (
            SELECT DISTINCT
                   exchange,
                   trade_date,
                   CAST(trade_date AS TIMESTAMP) + INTERVAL '1 hour'
                       AS preopen_cutoff
            FROM trade_calendar_versions
            WHERE exchange IN ({placeholders})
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
        [
            *normalized_exchanges,
            start_date - timedelta(days=30),
            end_date,
            cutoff,
            cutoff,
        ],
    ).fetchall()

    by_exchange: dict[str, list[tuple]] = {
        exchange: [] for exchange in normalized_exchanges
    }
    for row in rows:
        if row[2] is None:
            raise LookupError(
                f"calendar for {row[0]} on {row[1]} was not known by session pre-open"
            )
        if row[4] is None or int(row[4]) != 1:
            raise LookupError(
                f"ambiguous point-in-time calendar for {row[0]} on {row[1]}"
            )
        by_exchange[row[0]].append(row)

    session_sets = {
        exchange: tuple(
            row[1] for row in values if row[2] and row[1] >= start_date
        )
        for exchange, values in by_exchange.items()
    }
    if any(not sessions for sessions in session_sets.values()):
        raise LookupError("an A-share exchange has no open sessions in the requested range")
    unique_sets = set(session_sets.values())
    if len(unique_sets) != 1:
        raise LookupError("configured A-share exchanges do not share the same open sessions")
    sessions = next(iter(unique_sets))

    for exchange, values in by_exchange.items():
        open_rows = [row for row in values if row[2]]
        for previous, current in zip(open_rows, open_rows[1:], strict=False):
            if current[3] != previous[1]:
                raise LookupError(
                    f"calendar continuity gap for {exchange} before {current[1]}"
                )
    return sessions


def _decision_cutoff(next_session: date) -> datetime:
    """Use 09:00 China time on the execution date, before the 09:30 open."""
    return datetime.combine(next_session, time(9, 0), tzinfo=_CHINA_TZ)


def _next_session_is_known(
    connection,
    *,
    exchange: str,
    signal_date: date,
    next_session: date,
    asof: datetime,
) -> bool:
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    row = connection.execute(
        """
        WITH ranked AS (
            SELECT is_open, previous_trade_date,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY exchange, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM trade_calendar_versions
            WHERE exchange = ? AND trade_date = ?
              AND source_asof <= ? AND ingested_at <= ?
        )
        SELECT is_open, previous_trade_date, payload_variants
        FROM ranked
        WHERE version_rank = 1
        """,
        [exchange, next_session, cutoff, cutoff],
    ).fetchone()
    return bool(
        row is not None
        and bool(row[0])
        and row[1] == signal_date
        and int(row[2]) == 1
    )


def generate_technical_order_schedule(
    connection,
    sessions: Sequence[date],
    *,
    initial_cash: Decimal,
    config: TechnicalMomentumConfig = TechnicalMomentumConfig(),
    signal_start_date: date | None = None,
) -> TechnicalSignalSchedule:
    """Generate initial orders and a bounded queue of point-in-time candidates.

    Screens run only at the configured session frequency and use the 09:00
    Asia/Shanghai cutoff before the next open. The first screen creates initial
    orders; later screens supply candidates for vacant slots after exits.
    """
    ordered_sessions = tuple(sessions)
    if len(ordered_sessions) < 2:
        raise ValueError("at least two open sessions are required")
    if tuple(sorted(set(ordered_sessions))) != ordered_sessions:
        raise ValueError("sessions must be unique and strictly increasing")
    if initial_cash <= 0:
        raise ValueError("initial_cash must be positive")

    per_position_budget = (
        initial_cash
        * config.allocation_fraction
        * (Decimal("1") - config.cash_buffer_fraction)
    )
    remaining_allocation_budget = (
        initial_cash * (Decimal("1") - config.cash_buffer_fraction)
    )
    orders: list[BacktestOrder] = []
    decisions: list[TechnicalSignalDecision] = []
    entry_candidates: list[TechnicalSignalDecision] = []
    candidate_instrument_ids: set[str] = set()
    audits: list[TechnicalScreenAudit] = []
    signal_start_index = (
        0 if signal_start_date is None else ordered_sessions.index(signal_start_date)
    )
    first_signal_index = max(config.lookback_sessions - 1, signal_start_index)
    first_signal_date = (
        ordered_sessions[first_signal_index]
        if first_signal_index < len(ordered_sessions) - 1
        else None
    )

    signal_indices = range(
        first_signal_index,
        len(ordered_sessions) - 1,
        config.signal_frequency_sessions,
    )
    if len(signal_indices) > _MAX_SIGNAL_SCREENS:
        raise ValueError(
            "signal schedule exceeds 250 point-in-time screens; "
            "increase signal_frequency_sessions or shorten the date range"
        )
    for signal_index in signal_indices:
        signal_date = ordered_sessions[signal_index]
        next_session = ordered_sessions[signal_index + 1]
        decision_asof = _decision_cutoff(next_session)
        screen = calculate_technical_screen(
            connection,
            signal_date,
            asof=decision_asof,
            limit=config.screen_limit,
            lookback_sessions=config.lookback_sessions,
            exchanges=config.exchanges,
            decision_session=next_session,
        )
        excluded: dict[str, int] = {}
        selected_this_date = 0
        selected_this_screen: set[str] = set()

        for candidate in screen.items:
            if candidate.trade_date != signal_date:
                excluded["event_date_mismatch"] = (
                    excluded.get("event_date_mismatch", 0) + 1
                )
                continue
            if candidate.quality_status != "ready" or candidate.score is None:
                excluded["quality_gate"] = excluded.get("quality_gate", 0) + 1
                continue
            if candidate.score < config.minimum_score:
                excluded["score_below_minimum"] = (
                    excluded.get("score_below_minimum", 0) + 1
                )
                continue
            blocked_flags = set(candidate.risk_flags).intersection(
                config.excluded_risk_flags
            )
            if blocked_flags:
                excluded["excluded_risk_flags"] = (
                    excluded.get("excluded_risk_flags", 0) + 1
                )
                continue
            if candidate.instrument_id in selected_this_screen:
                excluded["duplicate_candidate"] = (
                    excluded.get("duplicate_candidate", 0) + 1
                )
                continue
            if candidate.exchange not in config.exchanges:
                excluded["exchange_not_configured"] = (
                    excluded.get("exchange_not_configured", 0) + 1
                )
                continue
            if selected_this_date >= config.max_positions:
                excluded["screen_candidate_limit_reached"] = (
                    excluded.get("screen_candidate_limit_reached", 0) + 1
                )
                continue
            if not _next_session_is_known(
                connection,
                exchange=candidate.exchange,
                signal_date=signal_date,
                next_session=next_session,
                asof=decision_asof,
            ):
                excluded["next_session_not_known"] = (
                    excluded.get("next_session_not_known", 0) + 1
                )
                continue

            if (
                candidate.instrument_id not in candidate_instrument_ids
                and len(candidate_instrument_ids) >= MAX_EXECUTION_INSTRUMENTS
            ):
                excluded["candidate_pool_cap_reached"] = (
                    excluded.get("candidate_pool_cap_reached", 0) + 1
                )
                continue
            candidate_instrument_ids.add(candidate.instrument_id)
            reference_close = Decimal(str(candidate.close))
            budget = (
                min(per_position_budget, remaining_allocation_budget)
                if signal_date == first_signal_date
                else per_position_budget
            )
            lots = (budget / reference_close / Decimal(config.lot_size)).to_integral_value(
                rounding=ROUND_FLOOR
            )
            quantity = int(lots) * config.lot_size
            if quantity <= 0:
                excluded["budget_below_one_lot"] = (
                    excluded.get("budget_below_one_lot", 0) + 1
                )
                continue

            order = OrderRequest(
                instrument_id=candidate.instrument_id,
                trade_date=next_session,
                side=OrderSide.BUY,
                quantity=quantity,
                lot_size=config.lot_size,
                signal_reason="technical_entry",
            )
            decision = TechnicalSignalDecision(
                signal_date=signal_date,
                decision_asof=decision_asof,
                execution_date=next_session,
                instrument_id=candidate.instrument_id,
                score=candidate.score,
                reasons=candidate.reasons,
                risk_flags=candidate.risk_flags,
                reference_close=reference_close,
                quantity=quantity,
            )
            entry_candidates.append(decision)
            if signal_date == first_signal_date:
                orders.append(BacktestOrder(signal_date=signal_date, order=order))
                decisions.append(decision)
                remaining_allocation_budget -= reference_close * quantity
            selected_this_screen.add(candidate.instrument_id)
            selected_this_date += 1

        audits.append(
            TechnicalScreenAudit(
                trade_date=signal_date,
                decision_asof=decision_asof,
                observed_instruments=screen.observed_instruments,
                eligible_instruments=screen.eligible_instruments,
                universe_instruments=screen.universe_instruments,
                classification_coverage_pct=screen.universe_classification_coverage_pct,
                selected_orders=selected_this_date,
                excluded_by_reason=excluded,
                warnings=screen.universe_data_warnings,
            )
        )

    return TechnicalSignalSchedule(
        orders=tuple(orders),
        decisions=tuple(decisions),
        audits=tuple(audits),
        entry_candidates=tuple(entry_candidates),
        limitations=(
            (
                "Signals are generated from event-date point-in-time technical screens "
                "using a 09:00 Asia/Shanghai cutoff before the next session open."
            ),
            (
                "Initial entries use the first screen; later point-in-time screens "
                "form a bounded queue for next-session replacement entries."
            ),
            (
                "Initial entries are capped by both per-position allocation and the "
                "shared portfolio allocation budget after reserving the cash buffer; "
                "replacement entries are sized from marked portfolio equity and "
                "available cash. Next-open gaps can still cause conservative execution "
                "rejection."
            ),
            (
                "Signal screens run at the configured session frequency; intermediate "
                "sessions do not generate new entries."
            ),
            (
                "The technical score is a rule-based research heuristic, not a "
                "validated forecast or investment recommendation."
            ),
        ),
    )



def _load_point_in_time_exit_bars(connection, instrument_ids, sessions):
    """Load exit-observation OHLC fields as known by each next-session pre-open."""
    ordered_sessions = tuple(sessions)
    if len(ordered_sessions) < 2:
        return {}
    trade_dates = list(ordered_sessions[:-1])
    cutoffs = [
        _decision_cutoff(ordered_sessions[index + 1])
        .astimezone(UTC)
        .replace(tzinfo=None)
        for index in range(len(trade_dates))
    ]
    cutoff_values = ", ".join("(?, ?)" for _ in trade_dates)
    cutoff_parameters = [
        value
        for trade_date, cutoff in zip(trade_dates, cutoffs, strict=True)
        for value in (trade_date, cutoff)
    ]
    rows = connection.execute(
        f"""
        WITH session_cutoffs(trade_date, cutoff) AS (
            VALUES {cutoff_values}
        ),
        ranked AS (
            SELECT b.instrument_id,
                   b.trade_date,
                   b.high,
                   b.close,
                   b.volume,
                   COUNT(DISTINCT b.payload_hash) OVER (
                       PARTITION BY b.instrument_id, b.trade_date, b.source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY b.instrument_id, b.trade_date
                       ORDER BY b.source_asof DESC, b.ingested_at DESC, b.payload_hash
                   ) AS version_rank
            FROM daily_bar_versions b
            JOIN session_cutoffs c ON c.trade_date = b.trade_date
            WHERE b.instrument_id IN (SELECT UNNEST(?))
              AND b.source_asof <= c.cutoff
              AND b.ingested_at <= c.cutoff
        )
        SELECT instrument_id, trade_date, high, close
        FROM ranked
        WHERE version_rank = 1
          AND payload_variants = 1
          AND volume > 0
        ORDER BY trade_date, instrument_id
        """,
        [*cutoff_parameters, list(instrument_ids)],
    ).fetchall()
    result = {}
    for instrument_id, trade_date, high, close in rows:
        result.setdefault(trade_date, {})[instrument_id] = (
            Decimal(str(high)),
            Decimal(str(close)),
        )
    return result


def _build_exit_callback(
    sessions,
    config: TechnicalMomentumConfig,
    point_in_time_bars_by_date,
    entry_candidates_by_date=None,
    first_signal_date=None,
):
    """Build a callback for next-session risk exits and candidate-based entries."""
    from collections import defaultdict

    session_index = {session: index for index, session in enumerate(sessions)}
    high_water: dict[str, Decimal] = {}
    pending_exits: set[str] = set()
    pending_exit_reasons: dict[str, str] = {}
    pending_target_quantities: dict[str, int] = {}
    pending_target_prices: dict[str, Decimal] = {}
    screen_dates = tuple(sorted(entry_candidates_by_date or {}))
    screen_ordinals = {screen_date: index for index, screen_date in enumerate(screen_dates)}

    def callback(state):
        lots_by_id: dict[str, list] = defaultdict(list)
        for lot in state.positions:
            lots_by_id[lot.instrument_id].append(lot)
        for instrument_id in tuple(pending_exits):
            if instrument_id not in lots_by_id:
                pending_exits.discard(instrument_id)
                pending_exit_reasons.pop(instrument_id, None)

        orders = []
        risk_exit_ids: set[str] = set()
        for instrument_id, lots in lots_by_id.items():
            point_in_time_bar = point_in_time_bars_by_date.get(
                state.trade_date, {}
            ).get(instrument_id)
            mark = point_in_time_bar[1] if point_in_time_bar is not None else None
            if point_in_time_bar is not None:
                high_water[instrument_id] = max(
                    high_water.get(instrument_id, point_in_time_bar[0]),
                    point_in_time_bar[0],
                )
            if instrument_id not in pending_exits and mark is not None:
                quantity = sum(lot.quantity for lot in lots)
                average_cost = sum(
                    (lot.cost_basis_per_share * lot.quantity for lot in lots),
                    start=Decimal("0"),
                ) / Decimal(quantity)
                peak = high_water.get(instrument_id, mark)
                first_acquired = min(lot.acquired_date for lot in lots)
                held_sessions = (
                    session_index[state.trade_date]
                    - session_index.get(first_acquired, session_index[state.trade_date])
                    + 1
                )
                fixed_stop = mark <= average_cost * (
                    Decimal("1") - config.stop_loss_fraction
                )
                trailing_stop = mark <= peak * (
                    Decimal("1") - config.trailing_stop_fraction
                )
                time_exit = held_sessions >= config.max_holding_sessions
                current_index = session_index[state.trade_date]
                trend_start = current_index - config.trend_exit_sessions + 1
                trend_closes = []
                if trend_start >= 0:
                    for session in sessions[trend_start : current_index + 1]:
                        historical_bar = point_in_time_bars_by_date.get(
                            session, {}
                        ).get(instrument_id)
                        if historical_bar is not None:
                            trend_closes.append(historical_bar[1])
                trend_exit = (
                    len(trend_closes) == config.trend_exit_sessions
                    and mark
                    < sum(trend_closes, start=Decimal("0"))
                    / Decimal(config.trend_exit_sessions)
                )
                if fixed_stop or trailing_stop or time_exit or trend_exit:
                    pending_exits.add(instrument_id)
                    pending_exit_reasons[instrument_id] = (
                        "stop_loss" if fixed_stop
                        else "trailing_stop" if trailing_stop
                        else "max_holding_period" if time_exit
                        else "moving_average_trend"
                    )

            if instrument_id not in pending_exits:
                continue
            risk_exit_ids.add(instrument_id)
            sellable = sum(
                lot.quantity for lot in lots
                if lot.acquired_date < state.next_session
            )
            if sellable:
                orders.append(
                    OrderRequest(
                        instrument_id=instrument_id,
                        trade_date=state.next_session,
                        side=OrderSide.SELL,
                        quantity=sellable,
                        lot_size=config.lot_size,
                        signal_reason=pending_exit_reasons.get(
                            instrument_id, "risk_exit"
                        ),
                    )
                )
        screen_ordinal = screen_ordinals.get(state.trade_date)
        is_rebalance_screen = (
            screen_ordinal is not None
            and screen_ordinal > 0
            and screen_ordinal % config.rebalance_every_screens == 0
            and state.trade_date != first_signal_date
        )
        if is_rebalance_screen:
            candidates = sorted(
                entry_candidates_by_date.get(state.trade_date, ()),
                key=lambda item: (-item.score, item.instrument_id),
            )
            marked_value = Decimal("0")
            fully_marked = True
            for instrument_id, lots in lots_by_id.items():
                mark = state.marks.get(instrument_id)
                if mark is None:
                    fully_marked = False
                    break
                marked_value += mark * sum(lot.quantity for lot in lots)
            if fully_marked and candidates:
                equity = state.cash + marked_value
                target_value = (
                    equity * (Decimal("1") - config.cash_buffer_fraction)
                    / Decimal(len(candidates))
                )
                pending_target_quantities.clear()
                pending_target_quantities.update(
                    {instrument_id: 0 for instrument_id in lots_by_id}
                )
                pending_target_prices.clear()
                for candidate in candidates:
                    current_lots = lots_by_id.get(candidate.instrument_id, ())
                    price = (
                        state.marks.get(candidate.instrument_id)
                        if current_lots
                        else candidate.reference_close
                    )
                    if price is None or price <= 0:
                        continue
                    target_lots = (
                        target_value / price / Decimal(config.lot_size)
                    ).to_integral_value(rounding=ROUND_FLOOR)
                    pending_target_quantities[candidate.instrument_id] = (
                        int(target_lots) * config.lot_size
                    )
                    pending_target_prices[candidate.instrument_id] = price

        marked_equity = None
        marked_value = Decimal("0")
        fully_marked = True
        for instrument_id, lots in lots_by_id.items():
            mark = state.marks.get(instrument_id)
            if mark is None:
                fully_marked = False
                break
            marked_value += mark * sum(lot.quantity for lot in lots)
        if fully_marked:
            marked_equity = state.cash + marked_value
        rebalance_cash_budget = (
            max(
                Decimal("0"),
                state.cash - marked_equity * config.cash_buffer_fraction,
            )
            if marked_equity is not None
            else Decimal("0")
        )
        for instrument_id in tuple(pending_target_quantities):
            if instrument_id in risk_exit_ids:
                pending_target_quantities[instrument_id] = 0
            current_quantity = sum(
                lot.quantity for lot in lots_by_id.get(instrument_id, ())
            )
            target_quantity = pending_target_quantities[instrument_id]
            difference = target_quantity - current_quantity
            if difference == 0:
                pending_target_quantities.pop(instrument_id, None)
                pending_target_prices.pop(instrument_id, None)
                continue
            if difference < 0:
                sellable = sum(
                    lot.quantity
                    for lot in lots_by_id.get(instrument_id, ())
                    if lot.acquired_date < state.next_session
                )
                quantity = min(-difference, sellable)
                if quantity < current_quantity:
                    quantity = quantity // config.lot_size * config.lot_size
                if quantity > 0 and instrument_id not in risk_exit_ids:
                    orders.append(
                        OrderRequest(
                            instrument_id=instrument_id,
                            trade_date=state.next_session,
                            side=OrderSide.SELL,
                            quantity=quantity,
                            lot_size=config.lot_size,
                            signal_reason="portfolio_rebalance",
                        )
                    )
                continue
            if instrument_id in risk_exit_ids or marked_equity is None:
                continue
            price = (
                state.marks.get(instrument_id)
                or pending_target_prices.get(instrument_id)
            )
            if price is None or price <= 0:
                continue
            quantity = difference // config.lot_size * config.lot_size
            affordable = (
                rebalance_cash_budget / price / Decimal(config.lot_size)
            ).to_integral_value(rounding=ROUND_FLOOR)
            quantity = min(quantity, int(affordable) * config.lot_size)
            if quantity > 0:
                orders.append(
                    OrderRequest(
                        instrument_id=instrument_id,
                        trade_date=state.next_session,
                        side=OrderSide.BUY,
                        quantity=quantity,
                        lot_size=config.lot_size,
                        signal_reason="portfolio_rebalance",
                    )
                )
                rebalance_cash_budget -= price * quantity

        if (
            entry_candidates_by_date
            and state.trade_date != first_signal_date
            and not pending_target_quantities
        ):
            marked_value = Decimal("0")
            fully_marked = True
            for instrument_id, lots in lots_by_id.items():
                mark = state.marks.get(instrument_id)
                if mark is None:
                    fully_marked = False
                    break
                marked_value += mark * sum(lot.quantity for lot in lots)
            equity = state.cash + marked_value if fully_marked else Decimal("0")
            available_budget = max(
                Decimal("0"),
                state.cash - equity * config.cash_buffer_fraction,
            )
            per_position_budget = equity * config.allocation_fraction
            pending_ids: set[str] = set()
            candidates = sorted(
                entry_candidates_by_date.get(state.trade_date, ()),
                key=lambda item: (-item.score, item.instrument_id),
            )
            for candidate in candidates:
                occupied = set(lots_by_id).union(pending_ids)
                if len(occupied) >= config.max_positions:
                    break
                if candidate.instrument_id in occupied:
                    continue
                budget = min(per_position_budget, available_budget)
                lots = (
                    budget
                    / candidate.reference_close
                    / Decimal(config.lot_size)
                ).to_integral_value(rounding=ROUND_FLOOR)
                quantity = int(lots) * config.lot_size
                if quantity <= 0:
                    continue
                orders.append(
                    OrderRequest(
                        instrument_id=candidate.instrument_id,
                        trade_date=state.next_session,
                        side=OrderSide.BUY,
                        quantity=quantity,
                        lot_size=config.lot_size,
                        signal_reason="portfolio_entry",
                    )
                )
                pending_ids.add(candidate.instrument_id)
                available_budget -= candidate.reference_close * quantity
        return tuple(orders)

    return callback


def _execute_technical_schedule(
    schedule: TechnicalSignalSchedule,
    execution_data: ExecutionMarketData,
    point_in_time_exit_bars: dict[date, dict[str, tuple[Decimal, Decimal]]],
    *,
    backtest_config: BacktestConfig,
    strategy_config: TechnicalMomentumConfig,
    first_signal_date: date | None,
    metrics_start_date: date | None = None,
) -> BacktestResult:
    sessions = execution_data.sessions
    entry_candidates_by_date: dict[date, list[TechnicalSignalDecision]] = {}
    for candidate in schedule.entry_candidates:
        entry_candidates_by_date.setdefault(candidate.signal_date, []).append(
            candidate
        )
    return run_backtest(
        schedule.orders,
        sessions=sessions,
        bars_by_date=execution_data.bars_by_date,
        config=backtest_config,
        input_limitations=(
            *execution_data.limitations,
            *execution_data.warnings,
            *schedule.limitations,
            (
                "Risk exits use close-confirmed fixed stop-loss, trailing stop, or "
                "maximum holding sessions, or a close below the configured "
                "simple moving average and execute no earlier than the next open."
            ),
            (
                "Unfilled or T+1-blocked exit orders remain pending and are retried "
                "on later sessions."
            ),
            (
                "Stop, trailing, and moving-average exit observations use daily bars "
                "available by the next-session 09:00 Asia/Shanghai cutoff."
            ),
        ),
        on_session_close=_build_exit_callback(
            sessions,
            strategy_config,
            point_in_time_exit_bars,
            entry_candidates_by_date,
            first_signal_date,
        ),
        metrics_start_date=metrics_start_date,
    )


def replay_technical_momentum_execution(
    template: TechnicalStrategyBacktest,
    backtest_config: BacktestConfig,
    *,
    metrics_start_date: date | None = None,
) -> TechnicalStrategyBacktest:
    """Replay the same point-in-time signals and market data with different costs."""
    result = _execute_technical_schedule(
        template.signal_schedule,
        template.execution_data,
        template.point_in_time_exit_bars,
        backtest_config=backtest_config,
        strategy_config=template.strategy_config,
        first_signal_date=template.first_signal_date,
        metrics_start_date=metrics_start_date,
    )
    return replace(template, result=result)


def run_technical_momentum_backtest(
    connection,
    *,
    start_date: date,
    end_date: date,
    data_asof: datetime,
    backtest_config: BacktestConfig,
    strategy_config: TechnicalMomentumConfig = TechnicalMomentumConfig(),
    signal_start_date: date | None = None,
    metrics_start_date: date | None = None,
) -> TechnicalStrategyBacktest:
    """Run point-in-time momentum entries with close-confirmed risk exits."""
    if data_asof.tzinfo is None:
        raise ValueError("data_asof must be timezone-aware")
    if data_asof.astimezone(UTC).date() < end_date:
        raise ValueError("data_asof must not precede end_date")

    sessions = load_a_share_sessions(
        connection,
        start_date=start_date,
        end_date=end_date,
        asof=data_asof,
        exchanges=strategy_config.exchanges,
    )
    if len(sessions) > MAX_EXECUTION_SESSIONS:
        raise ValueError(
            f"technical momentum backtests are limited to {MAX_EXECUTION_SESSIONS} sessions"
        )
    schedule = generate_technical_order_schedule(
        connection,
        sessions,
        initial_cash=backtest_config.initial_cash,
        config=strategy_config,
        signal_start_date=signal_start_date,
    )
    entry_candidates = getattr(schedule, "entry_candidates", ())
    if not schedule.orders and not entry_candidates:
        raise LookupError("no qualifying technical signals produced an order")
    instrument_ids = sorted(
        {item.order.instrument_id for item in schedule.orders}
        | {item.instrument_id for item in entry_candidates}
    )
    if len(instrument_ids) > MAX_EXECUTION_INSTRUMENTS:
        raise ValueError(
            "technical momentum backtests are limited to "
            f"{MAX_EXECUTION_INSTRUMENTS} unique instruments per run"
        )
    execution_data = load_execution_market_data(
        connection,
        instrument_ids,
        start_date=start_date,
        end_date=end_date,
        asof=data_asof,
    )
    if execution_data.sessions != sessions:
        raise LookupError(
            "execution-data sessions differ from the point-in-time signal calendar"
        )

    point_in_time_exit_bars = _load_point_in_time_exit_bars(
        connection, instrument_ids, sessions
    )
    signal_start_index = (
        0 if signal_start_date is None else sessions.index(signal_start_date)
    )
    first_signal_index = max(
        strategy_config.lookback_sessions - 1, signal_start_index
    )
    first_signal_date = (
        sessions[first_signal_index]
        if first_signal_index < len(sessions) - 1
        else None
    )
    result = _execute_technical_schedule(
        schedule,
        execution_data,
        point_in_time_exit_bars,
        backtest_config=backtest_config,
        strategy_config=strategy_config,
        first_signal_date=first_signal_date,
        metrics_start_date=metrics_start_date,
    )
    return TechnicalStrategyBacktest(
        strategy_name="technical_momentum_with_risk_exits",
        strategy_config=strategy_config,
        signal_schedule=schedule,
        execution_data=execution_data,
        result=result,
        point_in_time_exit_bars=point_in_time_exit_bars,
        first_signal_date=first_signal_date,
    )
