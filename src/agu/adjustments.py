"""Point-in-time reads for immutable adjustment-factor history.

This module deliberately resolves provider revisions only. It does not assume
that every vendor uses the same adjustment-factor direction or basis date.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class AdjustmentFactorVersion:
    instrument_id: str
    trade_date: date
    adj_factor: Decimal
    source: str
    source_asof: datetime
    ingested_at: datetime
    payload_hash: str


def load_adjustment_factor_history(
    connection,
    instrument_ids: Sequence[str],
    *,
    start_date: date,
    end_date: date,
    source: str,
    asof: datetime,
) -> tuple[AdjustmentFactorVersion, ...]:
    """Return one unambiguous factor revision per instrument/date at cutoff.

    Both provider publication time (source_asof) and local availability time
    (ingested_at) must be no later than the requested cutoff. A provider is
    mandatory so factors from different vendor conventions are never silently
    mixed. Conflicting latest payloads at identical timestamps fail closed.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    normalized_ids = tuple(dict.fromkeys(item.strip() for item in instrument_ids))
    if not normalized_ids or any(not item for item in normalized_ids):
        raise ValueError("instrument_ids must contain non-empty identifiers")
    if len(normalized_ids) > 1_000:
        raise ValueError("adjustment-factor reads are limited to 1000 instruments")
    source = source.strip()
    if not source:
        raise ValueError("source cannot be empty")

    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    rows = connection.execute(
        """
        WITH visible AS (
            SELECT instrument_id, trade_date, adj_factor, source,
                   source_asof, ingested_at, payload_hash,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, trade_date,
                                    source_asof, ingested_at
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS revision_rank
            FROM adjustment_factor_versions
            WHERE instrument_id IN (SELECT UNNEST(?))
              AND trade_date BETWEEN ? AND ?
              AND source = ?
              AND source_asof <= ?
              AND ingested_at <= ?
        )
        SELECT instrument_id, trade_date, adj_factor, source,
               source_asof, ingested_at, payload_hash, payload_variants
        FROM visible
        WHERE revision_rank = 1
        ORDER BY instrument_id, trade_date
        """,
        [list(normalized_ids), start_date, end_date, source, cutoff, cutoff],
    ).fetchall()

    conflicts = [
        (row[0], row[1])
        for row in rows
        if row[7] > 1
    ]
    if conflicts:
        sample = ", ".join(
            f"{instrument_id}@{trade_date.isoformat()}"
            for instrument_id, trade_date in conflicts[:5]
        )
        raise LookupError(
            "ambiguous latest adjustment-factor revisions at the requested "
            f"cutoff: {sample}"
        )

    return tuple(
        AdjustmentFactorVersion(
            instrument_id=row[0],
            trade_date=row[1],
            adj_factor=Decimal(row[2]),
            source=row[3],
            source_asof=row[4].replace(tzinfo=UTC),
            ingested_at=row[5].replace(tzinfo=UTC),
            payload_hash=row[6],
        )
        for row in rows
    )


def apply_forward_adjustment_asof(
    bars: Sequence[tuple[date, float, float, float, float]],
    factors: Sequence[AdjustmentFactorVersion],
) -> list[tuple[date, float, float, float, float]]:
    """Anchor forward-adjusted OHLC to the latest visible factor in ``factors``.

    Caller MUST pass only factors loaded with ``source_asof <= asof`` and
    ``ingested_at <= asof`` so the anchor never leaks future splits/dividends.
    Bars are ``(trade_date, open, high, low, close)``.
    """
    if not bars or not factors:
        return list(bars)
    ordered_factors = sorted(factors, key=lambda f: f.trade_date)
    anchor = float(ordered_factors[-1].adj_factor)
    if anchor <= 0:
        return list(bars)
    out: list[tuple[date, float, float, float, float]] = []
    f_idx = 0
    current_factor: float | None = None
    for t_date, op, hi, lo, cl in bars:
        while f_idx < len(ordered_factors) and ordered_factors[f_idx].trade_date <= t_date:
            val = float(ordered_factors[f_idx].adj_factor)
            if val > 0:
                current_factor = val
            f_idx += 1
        if current_factor is None:
            out.append((t_date, op, hi, lo, cl))
            continue
        ratio = current_factor / anchor
        out.append((t_date, op * ratio, hi * ratio, lo * ratio, cl * ratio))
    return out
