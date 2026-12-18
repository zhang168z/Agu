"""Point-in-time ex-post forward-return evaluation for similar chart patterns.

Only immutable daily-bar and exchange-calendar versions available and ingested
by the supplied query cutoff are eligible. Results remain descriptive
close-to-close observations, not executable strategy returns.
"""
from __future__ import annotations  # noqa: I001

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import fmean, median


DEFAULT_HORIZONS = (5, 10, 20, 60)


@dataclass(frozen=True, slots=True)
class ForwardOutcome:
    instrument_id: str
    event_date: date
    returns_pct: dict[int, float | None]


@dataclass(frozen=True, slots=True)
class HorizonSummary:
    horizon_sessions: int
    observations: int
    mean_return_pct: float | None
    median_return_pct: float | None
    positive_rate_pct: float | None
    best_return_pct: float | None
    worst_return_pct: float | None


@dataclass(frozen=True, slots=True)
class ForwardEvaluation:
    outcomes: tuple[ForwardOutcome, ...]
    summaries: tuple[HorizonSummary, ...]
    horizons: tuple[int, ...]
    limitations: tuple[str, ...]


def evaluate_forward_returns(
    connection,
    matches: Sequence[object],
    *,
    asof: datetime,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> ForwardEvaluation:
    """Evaluate returns using only bar/calendar versions available by asof.

    Horizons count exchange trading sessions after each match's end_date.
    Both source_asof and ingested_at must be no later than the query cutoff.
    Missing bars, ambiguous same-timestamp versions, and horizons beyond the
    cutoff remain unavailable rather than being imputed.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if not horizons or any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > 250
        for value in horizons
    ):
        raise ValueError("horizons must contain integers between 1 and 250")
    if len(set(horizons)) != len(horizons):
        raise ValueError("horizons must not contain duplicates")
    if len(matches) > 100:
        raise ValueError("matches cannot exceed 100")

    if not matches:
        return ForwardEvaluation(
            outcomes=(),
            summaries=tuple(
                HorizonSummary(horizon, 0, None, None, None, None, None)
                for horizon in horizons
            ),
            horizons=horizons,
            limitations=_limitations(),
        )

    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    cutoff_date = cutoff.date()
    match_values: list[str] = []
    parameters: list[object] = []
    for index, match in enumerate(matches):
        if match.end_date > cutoff_date:
            raise ValueError("match end_date cannot be later than asof")
        match_values.append("(?, ?, ?, ?)")
        parameters.extend(
            (index, match.instrument_id, match.exchange, match.end_date)
        )

    placeholders = ", ".join(match_values)
    query = f"""
        WITH requested_matches(match_index, instrument_id, exchange, event_date) AS (
            VALUES {placeholders}
        ),
        bar_ranked AS (
            SELECT instrument_id, trade_date, close,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM daily_bar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
              AND trade_date <= ?
              AND instrument_id IN (
                  SELECT DISTINCT instrument_id FROM requested_matches
              )
        ),
        bar_snapshot AS (
            SELECT instrument_id, trade_date, close
            FROM bar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        calendar_ranked AS (
            SELECT exchange, trade_date, is_open, previous_trade_date,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY exchange, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM trade_calendar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
              AND exchange IN (
                  SELECT DISTINCT exchange FROM requested_matches
              )
        ),
        calendar_snapshot AS (
            SELECT exchange, trade_date, is_open, previous_trade_date
            FROM calendar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        event_values AS (
            SELECT m.match_index, b.close AS event_close
            FROM requested_matches m
            LEFT JOIN bar_snapshot b
              ON b.instrument_id = m.instrument_id
             AND b.trade_date = m.event_date
        ),
        calendar_sequence AS (
            SELECT m.match_index, m.instrument_id, m.event_date, c.trade_date,
                   c.previous_trade_date,
                   ROW_NUMBER() OVER (
                       PARTITION BY m.match_index ORDER BY c.trade_date
                   ) AS session_offset,
                   LAG(c.trade_date) OVER (
                       PARTITION BY m.match_index ORDER BY c.trade_date
                   ) AS previous_available_date
            FROM requested_matches m
            JOIN calendar_snapshot c
              ON c.exchange = m.exchange
             AND c.is_open
             AND c.trade_date > m.event_date
             AND c.trade_date <= ?
        ),
        future_sessions AS (
            SELECT *,
                   SUM(
                       CASE
                           WHEN previous_trade_date IS DISTINCT FROM
                                COALESCE(previous_available_date, event_date)
                           THEN 1 ELSE 0
                       END
                   ) OVER (
                       PARTITION BY match_index
                       ORDER BY trade_date
                       ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                   ) AS calendar_gap_count
            FROM calendar_sequence
        ),
        future_values AS (
            SELECT f.match_index, f.session_offset,
                   CASE
                       WHEN f.calendar_gap_count = 0 THEN b.close
                       ELSE NULL
                   END AS future_close
            FROM future_sessions f
            LEFT JOIN bar_snapshot b
              ON b.instrument_id = f.instrument_id
             AND b.trade_date = f.trade_date
        )
        SELECT e.match_index, e.event_close,
               f.session_offset, f.future_close
        FROM event_values e
        LEFT JOIN future_values f
          ON f.match_index = e.match_index
         AND f.session_offset <= ?
        ORDER BY e.match_index, f.session_offset
    """
    parameters.extend(
        (cutoff, cutoff, cutoff_date, cutoff, cutoff, cutoff_date, max(horizons))
    )
    rows = connection.execute(query, parameters).fetchall()

    event_closes: dict[int, float | None] = {}
    future_closes: dict[int, dict[int, float | None]] = {
        index: {} for index in range(len(matches))
    }
    for match_index, event_close, session_offset, future_close in rows:
        event_closes[int(match_index)] = (
            None if event_close is None else float(event_close)
        )
        if session_offset is not None:
            future_closes[int(match_index)][int(session_offset)] = (
                None if future_close is None else float(future_close)
            )

    outcomes: list[ForwardOutcome] = []
    for index, match in enumerate(matches):
        event_close = event_closes.get(index)
        values: dict[int, float | None] = {}
        for horizon in horizons:
            future_close = future_closes[index].get(horizon)
            if event_close is None or event_close <= 0 or future_close is None:
                values[horizon] = None
            else:
                values[horizon] = round(
                    (future_close / event_close - 1.0) * 100.0,
                    6,
                )
        outcomes.append(
            ForwardOutcome(
                instrument_id=match.instrument_id,
                event_date=match.end_date,
                returns_pct=values,
            )
        )

    summaries: list[HorizonSummary] = []
    for horizon in horizons:
        values = [
            outcome.returns_pct[horizon]
            for outcome in outcomes
            if outcome.returns_pct[horizon] is not None
        ]
        summaries.append(
            HorizonSummary(
                horizon_sessions=horizon,
                observations=len(values),
                mean_return_pct=(
                    None if not values else round(fmean(values), 6)
                ),
                median_return_pct=(
                    None if not values else round(median(values), 6)
                ),
                positive_rate_pct=(
                    None
                    if not values
                    else round(
                        sum(value > 0 for value in values) / len(values) * 100.0,
                        6,
                    )
                ),
                best_return_pct=None if not values else max(values),
                worst_return_pct=None if not values else min(values),
            )
        )

    return ForwardEvaluation(
        outcomes=tuple(outcomes),
        summaries=tuple(summaries),
        horizons=horizons,
        limitations=_limitations(),
    )


def _limitations() -> tuple[str, ...]:
    return (
        (
            "Daily-bar and exchange-calendar versions are filtered by both "
            "source_asof and ingested_at at the query cutoff."
        ),
        (
            "Conflicting payloads at the selected source timestamp are excluded; "
            "missing bars and sessions beyond the cutoff remain unavailable."
        ),
        (
            "Calendar continuity is checked with previous_trade_date; horizons after "
            "a missing or discontinuous calendar session remain unavailable."
        ),
        "Outcomes are close-to-close observations, not executable trade returns.",
        "Fees, slippage, price limits, order queues, partial fills, and fills are not modelled.",
        (
            "The query-time snapshot does not reconstruct a survivorship-free "
            "universe separately for every historical candidate date."
        ),
        (
            "Historical provider coverage is limited to timestamped versions "
            "actually imported; schema migration does not invent history."
        ),
        "This is descriptive ex-post research, not a forecast or trading signal.",
        (
            "Overlapping matches from the same instrument may not be independent; "
            "summary observations are not deduplicated."
        ),
        (
            "Evaluation covers only the returned top matches, not every candidate "
            "window scanned by the matcher."
        ),
    )
