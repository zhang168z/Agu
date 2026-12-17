"""Descriptive market-wide limit and first-to-second-board statistics."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from agu.price_limits import LimitState


@dataclass(frozen=True, slots=True)
class InstrumentLimitState:
    instrument_id: str
    state: LimitState
    previous_limit_up_streak: int | None = None


@dataclass(frozen=True, slots=True)
class MarketLimitSummary:
    observed_count: int
    known_count: int
    unknown_count: int
    limit_up_count: int
    one_word_limit_up_count: int
    touched_up_unsealed_count: int
    limit_down_count: int
    one_word_limit_down_count: int
    touched_down_unsealed_count: int
    promotion_sample_count: int
    promoted_count: int
    promotion_rate_pct: Decimal | None
    coverage_pct: Decimal | None


def summarize_market_limits(rows: list[InstrumentLimitState]) -> MarketLimitSummary:
    """Summarize classified instruments without treating missing classifications as zero."""
    instrument_ids = [row.instrument_id for row in rows]
    if any(not instrument_id.strip() for instrument_id in instrument_ids):
        raise ValueError("instrument_id cannot be empty")
    if len(set(instrument_ids)) != len(instrument_ids):
        raise ValueError("duplicate instrument_id in market limit observations")

    unknown = sum(row.state == LimitState.UNKNOWN for row in rows)
    known = len(rows) - unknown
    up_states = {LimitState.LIMIT_UP, LimitState.ONE_WORD_LIMIT_UP}
    down_states = {LimitState.LIMIT_DOWN, LimitState.ONE_WORD_LIMIT_DOWN}
    eligible = [
        row
        for row in rows
        if row.previous_limit_up_streak == 1 and row.state != LimitState.UNKNOWN
    ]
    promoted = sum(row.state in up_states for row in eligible)

    return MarketLimitSummary(
        observed_count=len(rows),
        known_count=known,
        unknown_count=unknown,
        limit_up_count=sum(row.state in up_states for row in rows),
        one_word_limit_up_count=sum(
            row.state == LimitState.ONE_WORD_LIMIT_UP for row in rows
        ),
        touched_up_unsealed_count=sum(
            row.state == LimitState.TOUCHED_UP_UNSEALED for row in rows
        ),
        limit_down_count=sum(row.state in down_states for row in rows),
        one_word_limit_down_count=sum(
            row.state == LimitState.ONE_WORD_LIMIT_DOWN for row in rows
        ),
        touched_down_unsealed_count=sum(
            row.state == LimitState.TOUCHED_DOWN_UNSEALED for row in rows
        ),
        promotion_sample_count=len(eligible),
        promoted_count=promoted,
        promotion_rate_pct=(
            Decimal(promoted) / Decimal(len(eligible)) * 100 if eligible else None
        ),
        coverage_pct=Decimal(known) / Decimal(len(rows)) * 100 if rows else None,
    )
