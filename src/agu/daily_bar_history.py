"""Source-specific point-in-time reads from append-only daily-bar versions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class VersionedDailyBar:
    instrument_id: str
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal | None
    source: str
    source_asof: datetime


@dataclass(frozen=True, slots=True)
class DailyBarHistory:
    source: str
    asof: datetime
    ambiguous_keys: int
    items: tuple[VersionedDailyBar, ...]


def query_daily_bars_asof(
    connection,
    *,
    source: str,
    asof: datetime,
    start_date: date | None = None,
    end_date: date | None = None,
    instrument_id: str | None = None,
    limit: int = 2_000,
) -> DailyBarHistory:
    """Return the latest unambiguous source version available at an information cutoff.

    A source must be selected explicitly to avoid silently mixing providers. If the
    latest timestamp for an instrument/session has multiple distinct payloads, that
    key is excluded and counted as ambiguous rather than arbitrarily choosing one.
    """
    source = source.strip()
    if not source or len(source) > 100:
        raise ValueError("source must contain 1 to 100 characters")
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    if instrument_id is not None and (
        not instrument_id.strip() or len(instrument_id) > 32
    ):
        raise ValueError("instrument_id must be a non-empty identifier of at most 32 characters")
    if not 1 <= limit <= 2_000:
        raise ValueError("limit must be between 1 and 2000")

    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    filters = ["source = ?", "source_asof <= ?", "ingested_at <= ?"]
    params: list[object] = [source, cutoff, cutoff]
    if start_date is not None:
        filters.append("trade_date >= ?")
        params.append(start_date)
    if end_date is not None:
        filters.append("trade_date <= ?")
        params.append(end_date)
    if instrument_id is not None:
        filters.append("instrument_id = ?")
        params.append(instrument_id.strip())
    where_clause = " AND ".join(filters)

    base = f"""
        WITH eligible AS (
            SELECT instrument_id, trade_date, open, high, low, close, volume,
                   turnover, source, source_asof, payload_hash, ingest_batch_id
            FROM daily_bar_versions
            WHERE {where_clause}
        ),
        latest_timestamp AS (
            SELECT instrument_id, trade_date, MAX(source_asof) AS latest_asof
            FROM eligible
            GROUP BY instrument_id, trade_date
        ),
        latest_rows AS (
            SELECT e.*,
                   COUNT(*) OVER (
                       PARTITION BY e.instrument_id, e.trade_date
                   ) AS latest_variants
            FROM eligible e
            JOIN latest_timestamp t
              ON t.instrument_id = e.instrument_id
             AND t.trade_date = e.trade_date
             AND t.latest_asof = e.source_asof
        )
    """
    ambiguous = connection.execute(
        base
        + """
        SELECT COUNT(*) FROM (
            SELECT instrument_id, trade_date
            FROM latest_rows
            WHERE latest_variants > 1
            GROUP BY instrument_id, trade_date
        )
        """,
        params,
    ).fetchone()[0]
    rows = connection.execute(
        base
        + """
        SELECT instrument_id, trade_date, open, high, low, close, volume,
               turnover, source, source_asof
        FROM latest_rows
        WHERE latest_variants = 1
        ORDER BY trade_date DESC, instrument_id
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return DailyBarHistory(
        source=source,
        asof=asof.astimezone(UTC),
        ambiguous_keys=int(ambiguous),
        items=tuple(
            VersionedDailyBar(
                instrument_id=row[0],
                trade_date=row[1],
                open=row[2],
                high=row[3],
                low=row[4],
                close=row[5],
                volume=int(row[6]),
                turnover=row[7],
                source=row[8],
                source_asof=row[9],
            )
            for row in rows
        ),
    )
