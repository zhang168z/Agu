"""Ex-post forward-return evaluation for historical pattern matches.

This module reports close-to-close research outcomes only. It does not model
execution, fees, slippage, price limits, suspensions as executable fills, or
point-in-time revisions of canonical daily bars.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from collections.abc import Sequence
from datetime import date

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
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> ForwardEvaluation:
    """Evaluate close-to-close returns after each match's end_date.

    Horizons count exchange trading sessions, not calendar days. A horizon is
    unavailable when the corresponding session has no canonical daily bar.
    """
    if not horizons or any(
        isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 250
        for value in horizons
    ):
        raise ValueError("horizons must contain integers between 1 and 250")
    if len(set(horizons)) != len(horizons):
        raise ValueError("horizons must not contain duplicates")
    max_horizon = max(horizons)
    outcomes: list[ForwardOutcome] = []

    for match in matches:
        event_row = connection.execute(
            """
            SELECT close
            FROM daily_bars
            WHERE instrument_id = ? AND trade_date = ?
            """,
            [match.instrument_id, match.end_date],
        ).fetchone()
        event_close = None if event_row is None else float(event_row[0])
        future_rows = connection.execute(
            """
            WITH future_sessions AS (
                SELECT trade_date,
                       ROW_NUMBER() OVER (ORDER BY trade_date) AS session_offset
                FROM trade_calendar
                WHERE exchange = ? AND is_open AND trade_date > ?
            )
            SELECT s.session_offset, b.close
            FROM future_sessions s
            LEFT JOIN daily_bars b
              ON b.instrument_id = ? AND b.trade_date = s.trade_date
            WHERE s.session_offset <= ?
            ORDER BY s.session_offset
            """,
            [match.exchange, match.end_date, match.instrument_id, max_horizon],
        ).fetchall()
        close_by_offset = {
            int(offset): None if close is None else float(close)
            for offset, close in future_rows
        }
        values: dict[int, float | None] = {}
        for horizon in horizons:
            future_close = close_by_offset.get(horizon)
            if event_close is None or event_close <= 0 or future_close is None:
                values[horizon] = None
            else:
                values[horizon] = round((future_close / event_close - 1.0) * 100.0, 6)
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
                mean_return_pct=None if not values else round(statistics.fmean(values), 6),
                median_return_pct=None if not values else round(statistics.median(values), 6),
                positive_rate_pct=(
                    None if not values
                    else round(sum(value > 0 for value in values) / len(values) * 100.0, 6)
                ),
                best_return_pct=None if not values else max(values),
                worst_return_pct=None if not values else min(values),
            )
        )

    return ForwardEvaluation(
        outcomes=tuple(outcomes),
        summaries=tuple(summaries),
        horizons=horizons,
        limitations=(
            "Outcomes are close-to-close observations, not executable trade returns.",
            "The calculation does not model fees, slippage, price limits, order queues, or fills.",
            (
                "Missing daily bars make that horizon unavailable; "
                "this is not proof of a tradable exit."
            ),
            (
                "Future outcomes use the latest canonical daily bars and are not "
                "revision-aware point-in-time data."
            ),
            (
                "The current instrument master and historical matches are not "
                "a survivorship-bias-free universe."
            ),
            "This is descriptive ex-post research, not a forecast, probability, or trading signal.",
            (
                "Overlapping matches from the same instrument may not be independent; "
                "summary observations are not deduplicated."
            ),
            (
                "Evaluation covers only the returned top matches, not every candidate "
                "window scanned by the matcher."
            ),
        ),
    )
