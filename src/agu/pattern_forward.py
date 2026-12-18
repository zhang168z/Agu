"""Point-in-time ex-post forward-return and dependence evaluation.

Only immutable daily-bar, exchange-calendar, and market-review versions
available by the supplied query cutoff are eligible. Results are descriptive
close-to-close observations, not executable strategy returns.
"""
from __future__ import annotations  # noqa: I001

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import fmean, median


DEFAULT_HORIZONS = (5, 10, 20, 60)
_UNAVAILABLE_PHASES = {
    "unavailable",
    "ambiguous_multiple_indices",
    "insufficient_data",
}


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
class RegimeHorizonSummary:
    regime_phase: str
    horizon_sessions: int
    observations: int
    mean_return_pct: float | None
    median_return_pct: float | None
    positive_rate_pct: float | None


@dataclass(frozen=True, slots=True)
class ForwardEvaluation:
    outcomes: tuple[ForwardOutcome, ...]
    summaries: tuple[HorizonSummary, ...]
    horizons: tuple[int, ...]
    limitations: tuple[str, ...]
    non_overlapping_match_count: int
    overlap_excluded_count: int
    non_overlapping_summaries: tuple[HorizonSummary, ...]
    regime_index_id: str | None
    regime_classified_matches: int
    regime_unavailable_matches: int
    regime_coverage_pct: float | None
    regime_summaries: tuple[RegimeHorizonSummary, ...]


def evaluate_forward_returns(
    connection,
    matches: Sequence[object],
    *,
    asof: datetime,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    regime_index_id: str | None = None,
) -> ForwardEvaluation:
    """Evaluate point-in-time forward returns and overlap/regime breakdowns.

    Horizons count exchange trading sessions after each match's end_date.
    Both source_asof and ingested_at must be no later than the query cutoff.
    Market regime labels come only from a review snapshot available by the
    event date's end-of-day cutoff and the query cutoff.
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
    if regime_index_id is not None:
        regime_index_id = regime_index_id.strip()
        if not regime_index_id or len(regime_index_id) > 32:
            raise ValueError("regime_index_id must contain 1 to 32 characters")

    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    cutoff_date = cutoff.date()
    for match in matches:
        if match.end_date > cutoff_date:
            raise ValueError("match end_date cannot be later than asof")
        if match.start_date > match.end_date:
            raise ValueError("match start_date cannot be later than end_date")

    selected_indices = _select_non_overlapping_matches(matches)
    if not matches:
        return ForwardEvaluation(
            outcomes=(),
            summaries=_summarize((), (), horizons),
            horizons=horizons,
            limitations=_limitations(),
            non_overlapping_match_count=0,
            overlap_excluded_count=0,
            non_overlapping_summaries=_summarize((), (), horizons),
            regime_index_id=regime_index_id,
            regime_classified_matches=0,
            regime_unavailable_matches=0,
            regime_coverage_pct=None,
            regime_summaries=(),
        )

    match_values: list[str] = []
    parameters: list[object] = []
    for index, match in enumerate(matches):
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

    outcome_tuple = tuple(outcomes)
    summaries = _summarize(outcome_tuple, range(len(outcomes)), horizons)
    non_overlapping_summaries = _summarize(
        outcome_tuple,
        selected_indices,
        horizons,
    )

    regime_by_index, resolved_index_id = _load_match_regimes(
        connection,
        matches,
        cutoff=cutoff,
        regime_index_id=regime_index_id,
    )
    regime_phases = {
        index: regime_by_index.get(index, "unavailable")
        for index in selected_indices
    }
    classified = sum(
        phase not in _UNAVAILABLE_PHASES for phase in regime_phases.values()
    )
    unavailable = len(selected_indices) - classified
    regime_coverage = (
        None
        if not selected_indices
        else round(classified / len(selected_indices) * 100.0, 6)
    )
    regime_summaries: list[RegimeHorizonSummary] = []
    for phase in sorted(set(regime_phases.values())):
        phase_indices = [
            index for index, value in regime_phases.items() if value == phase
        ]
        for summary in _summarize(outcome_tuple, phase_indices, horizons):
            regime_summaries.append(
                RegimeHorizonSummary(
                    regime_phase=phase,
                    horizon_sessions=summary.horizon_sessions,
                    observations=summary.observations,
                    mean_return_pct=summary.mean_return_pct,
                    median_return_pct=summary.median_return_pct,
                    positive_rate_pct=summary.positive_rate_pct,
                )
            )

    return ForwardEvaluation(
        outcomes=outcome_tuple,
        summaries=summaries,
        horizons=horizons,
        limitations=_limitations(),
        non_overlapping_match_count=len(selected_indices),
        overlap_excluded_count=len(matches) - len(selected_indices),
        non_overlapping_summaries=non_overlapping_summaries,
        regime_index_id=resolved_index_id,
        regime_classified_matches=classified,
        regime_unavailable_matches=unavailable,
        regime_coverage_pct=regime_coverage,
        regime_summaries=tuple(regime_summaries),
    )


def _select_non_overlapping_matches(matches: Sequence[object]) -> tuple[int, ...]:
    """Greedily retain the most similar non-overlapping window per instrument."""
    ranked_indices = sorted(
        range(len(matches)),
        key=lambda index: (
            -float(matches[index].similarity_pct),
            matches[index].end_date,
            matches[index].instrument_id,
            matches[index].start_date,
        ),
    )
    accepted: dict[str, list[tuple[date, date]]] = {}
    selected: list[int] = []
    for index in ranked_indices:
        match = matches[index]
        intervals = accepted.setdefault(match.instrument_id, [])
        overlaps = any(
            match.start_date <= accepted_end and match.end_date >= accepted_start
            for accepted_start, accepted_end in intervals
        )
        if overlaps:
            continue
        intervals.append((match.start_date, match.end_date))
        selected.append(index)
    return tuple(sorted(selected))


def _load_match_regimes(
    connection,
    matches: Sequence[object],
    *,
    cutoff: datetime,
    regime_index_id: str | None,
) -> tuple[dict[int, str], str | None]:
    """Load same-day persisted regimes without using later review snapshots."""
    if not matches:
        return {}, regime_index_id

    requested_values: list[str] = []
    parameters: list[object] = []
    for index, match in enumerate(matches):
        requested_values.append("(?, ?)")
        parameters.extend((index, match.end_date))
    index_filter = ""
    if regime_index_id is not None:
        index_filter = "AND index_id = ?"

    query = f"""
        WITH requested_matches(match_index, event_date) AS (
            VALUES {", ".join(requested_values)}
        ),
        review_ranked AS (
            SELECT trade_date, index_id, review_asof, created_at, payload_hash,
                   json_extract_string(report_json, '$.regime.phase') AS phase,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY trade_date, index_id, review_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY trade_date, index_id
                       ORDER BY review_asof DESC, created_at DESC, payload_hash
                   ) AS version_rank
            FROM market_review_versions
            WHERE trade_date IN (
                SELECT DISTINCT event_date FROM requested_matches
            )
              AND review_asof <= ?
              AND created_at <= ?
              AND review_asof < CAST(trade_date AS TIMESTAMP) + INTERVAL '1 day'
              AND created_at < CAST(trade_date AS TIMESTAMP) + INTERVAL '1 day'
              {index_filter}
        ),
        selected_reviews AS (
            SELECT trade_date, index_id, phase
            FROM review_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        daily_regimes AS (
            SELECT trade_date,
                   COUNT(DISTINCT index_id) AS index_count,
                   MAX(index_id) AS index_id,
                   MAX(phase) AS phase
            FROM selected_reviews
            GROUP BY trade_date
        )
        SELECT m.match_index, d.index_count, d.index_id, d.phase
        FROM requested_matches m
        LEFT JOIN daily_regimes d ON d.trade_date = m.event_date
        ORDER BY m.match_index
    """
    parameters.extend((cutoff, cutoff))
    if regime_index_id is not None:
        parameters.append(regime_index_id)
    rows = connection.execute(query, parameters).fetchall()

    assignments: dict[int, str] = {}
    resolved_ids: set[str] = set()
    for match_index, index_count, index_id, phase in rows:
        if index_count is None:
            assignments[int(match_index)] = "unavailable"
        elif int(index_count) > 1:
            assignments[int(match_index)] = "ambiguous_multiple_indices"
        elif phase is None:
            assignments[int(match_index)] = "unavailable"
        else:
            assignments[int(match_index)] = str(phase)
            resolved_ids.add(str(index_id))
    resolved_index = (
        regime_index_id
        if regime_index_id is not None
        else next(iter(resolved_ids)) if len(resolved_ids) == 1 else None
    )
    return assignments, resolved_index


def _summarize(
    outcomes: Sequence[ForwardOutcome],
    indices: Sequence[int],
    horizons: tuple[int, ...],
) -> tuple[HorizonSummary, ...]:
    summaries: list[HorizonSummary] = []
    for horizon in horizons:
        values = [
            outcomes[index].returns_pct[horizon]
            for index in indices
            if outcomes[index].returns_pct[horizon] is not None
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
    return tuple(summaries)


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
        (
            "Overlap control greedily keeps the highest-similarity non-overlapping "
            "windows per instrument; it reduces duplicated windows but does not "
            "guarantee statistical independence."
        ),
        (
            "Regime labels use persisted daily-review snapshots created and available "
            "by the event date's end of day; missing or ambiguous index snapshots "
            "are reported as unavailable rather than inferred."
        ),
        "The market-regime heuristic is experimental and is not a trade signal.",
        "This is descriptive ex-post research, not a forecast or trading signal.",
        (
            "Evaluation covers only the returned top matches, not every candidate "
            "window scanned by the matcher; similarity-based retrieval can introduce "
            "selection bias."
        ),
    )
