"""Explainable nearest-neighbour matching for user-labelled daily chart samples.

The matcher compares normalized OHLCV shape features from locally stored daily bars.
It is a retrieval aid, not a predictive model or a trading signal.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import UTC, date, datetime


@dataclass(frozen=True, slots=True)
class PatternBar:
    instrument_id: str
    name: str
    exchange: str
    trade_date: date
    session_rank: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True, slots=True)
class PatternMatch:
    instrument_id: str
    name: str
    exchange: str
    start_date: date
    end_date: date
    similarity_pct: float


@dataclass(frozen=True, slots=True)
class PatternMatchResult:
    sample_id: str
    sample_label: str
    sample_instrument_id: str
    sample_trade_date: date
    asof: datetime
    window_sessions: int
    candidates_scanned: int
    matches: tuple[PatternMatch, ...]
    method: str = "scaled_ohlcv_weighted_rms_v1"


def _window_signature(bars: list[PatternBar]) -> tuple[float, ...] | None:
    """Build a 20-session signature from 21 consecutive exchange sessions."""
    if len(bars) != 21:
        return None
    if any(
        bars[index].session_rank != bars[index - 1].session_rank - 1
        for index in range(1, len(bars))
    ):
        return None
    if any(
        bar.close <= 0
        or bar.open <= 0
        or bar.high < max(bar.open, bar.close)
        or bar.low > min(bar.open, bar.close)
        or bar.high < bar.low
        or bar.volume < 0
        for bar in bars
    ):
        return None

    volumes = [bar.volume for bar in bars[1:]]
    median_volume = statistics.median(volumes)
    features: list[float] = []
    for previous, current in zip(bars[:-1], bars[1:], strict=True):
        previous_close = previous.close
        day_range = current.high - current.low
        close_position = (
            0.5 if day_range <= 0 else (current.close - current.low) / day_range
        )
        volume_ratio = (
            1.0 if median_volume <= 0 else max(current.volume, 1.0) / median_volume
        )
        features.extend(
            (
                (current.close / previous_close - 1.0) / 0.03,
                ((current.close - current.open) / previous_close) / 0.03,
                (day_range / previous_close) / 0.05,
                (close_position - 0.5) / 0.5,
                math.log(volume_ratio) / 1.0,
            )
        )
    return tuple(features)


def _similarity(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    if len(left) != len(right) or not left:
        raise ValueError("pattern signatures must have the same non-zero length")
    distance = math.sqrt(
        sum((a - b) ** 2 for a, b in zip(left, right, strict=True)) / len(left)
    )
    return math.exp(-distance) * 100.0


def _to_bar(row: tuple) -> PatternBar:
    return PatternBar(
        instrument_id=row[0],
        name=row[1],
        exchange=row[2],
        trade_date=row[3],
        session_rank=int(row[4]),
        open=float(row[5]),
        high=float(row[6]),
        low=float(row[7]),
        close=float(row[8]),
        volume=float(row[9]),
    )


def find_similar_patterns(
    connection,
    *,
    sample_id: str,
    asof: datetime,
    lookback_sessions: int = 120,
    limit: int = 20,
) -> PatternMatchResult:
    """Match a labelled sample against consecutive historical OHLCV windows.

    The scan is bounded to the requested exchange sessions and streams one instrument
    group at a time. Daily bars, instrument metadata, and exchange sessions are
    selected from immutable source versions available by the requested asof cutoff.
    This is a point-in-time
    data snapshot at query time, not a survivorship-free universe reconstructed for
    each historical candidate date.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if not 60 <= lookback_sessions <= 250:
        raise ValueError("lookback_sessions must be between 60 and 250")
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")

    sample = connection.execute(
        """
        SELECT sample_id, instrument_id, trade_date, timeframe, label
        FROM chart_samples WHERE sample_id = ?
        """,
        [sample_id],
    ).fetchone()
    if sample is None:
        raise LookupError("chart sample not found")
    _, sample_instrument, sample_date, timeframe, sample_label = sample
    if not sample_instrument or sample_date is None:
        raise ValueError("sample must include instrument_id and trade_date")
    if timeframe != "daily":
        raise ValueError("only daily chart samples can be matched")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    if sample_date > cutoff.date():
        raise ValueError("sample trade_date cannot be later than asof")

    target_rows = connection.execute(
        """
        WITH bar_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM daily_bar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        bar_snapshot AS (
            SELECT * FROM bar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        master_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM instrument_master_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        master_snapshot AS (
            SELECT * FROM master_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        calendar_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY exchange, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM trade_calendar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        calendar_snapshot AS (
            SELECT * FROM calendar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        ranked_sessions AS (
            SELECT exchange, trade_date,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange ORDER BY trade_date DESC
                   ) AS session_rank
            FROM calendar_snapshot
            WHERE is_open AND trade_date <= ?
        )
        SELECT b.instrument_id, i.name, i.exchange, b.trade_date,
               c.session_rank, b.open, b.high, b.low, b.close, b.volume
        FROM bar_snapshot b
        JOIN master_snapshot i ON i.instrument_id = b.instrument_id
        JOIN ranked_sessions c
          ON c.exchange = i.exchange AND c.trade_date = b.trade_date
        WHERE b.instrument_id = ? AND b.trade_date <= ?
          AND c.session_rank <= ?
          AND i.instrument_type = 'stock'
          AND (i.list_date IS NULL OR i.list_date <= b.trade_date)
          AND (i.delist_date IS NULL OR i.delist_date >= b.trade_date)
        ORDER BY b.trade_date
        """,
        [
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff.date(),
            sample_instrument,
            sample_date,
            lookback_sessions,
        ],
    ).fetchall()
    if not target_rows:
        raise LookupError(
            "no versioned bars, instrument metadata, and exchange sessions are available by asof"
        )
    target_bars = [_to_bar(row) for row in target_rows]
    target_index = next(
        (index for index, bar in enumerate(target_bars) if bar.trade_date == sample_date),
        None,
    )
    if target_index is None or target_index < 20:
        raise LookupError("sample does not have 21 eligible consecutive daily bars")
    target_window = target_bars[target_index - 20 : target_index + 1]
    target_signature = _window_signature(target_window)
    if target_signature is None:
        raise LookupError("sample window contains invalid or missing daily bars")

    query = """
        WITH bar_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM daily_bar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        bar_snapshot AS (
            SELECT * FROM bar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        master_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM instrument_master_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        master_snapshot AS (
            SELECT * FROM master_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        calendar_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY exchange, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM trade_calendar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        calendar_snapshot AS (
            SELECT * FROM calendar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        ranked_sessions AS (
            SELECT exchange, trade_date,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange ORDER BY trade_date DESC
                   ) AS session_rank
            FROM calendar_snapshot
            WHERE is_open AND trade_date <= ?
        )
        SELECT b.instrument_id, i.name, i.exchange, b.trade_date,
               c.session_rank, b.open, b.high, b.low, b.close, b.volume
        FROM bar_snapshot b
        JOIN master_snapshot i ON i.instrument_id = b.instrument_id
        JOIN ranked_sessions c
          ON c.exchange = i.exchange AND c.trade_date = b.trade_date
        WHERE c.session_rank <= ?
          AND i.instrument_type = 'stock'
          AND (i.list_date IS NULL OR i.list_date <= b.trade_date)
          AND (i.delist_date IS NULL OR i.delist_date >= b.trade_date)
        ORDER BY b.instrument_id, b.trade_date
    """
    cursor = connection.execute(
        query,
        [
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff.date(),
            lookback_sessions,
        ],
    )
    scanned = 0
    best: list[PatternMatch] = []
    current_id: str | None = None
    group: list[PatternBar] = []

    def score_group(bars: list[PatternBar]) -> None:
        nonlocal scanned, best
        if len(bars) < 21:
            return
        for end in range(20, len(bars)):
            window = bars[end - 20 : end + 1]
            signature = _window_signature(window)
            if signature is None:
                continue
            if (
                bars[end].instrument_id == sample_instrument
                and window[0].trade_date <= sample_date <= window[-1].trade_date
            ):
                continue
            scanned += 1
            similarity = _similarity(target_signature, signature)
            best.append(
                PatternMatch(
                    instrument_id=bars[end].instrument_id,
                    name=bars[end].name,
                    exchange=bars[end].exchange,
                    start_date=window[0].trade_date,
                    end_date=window[-1].trade_date,
                    similarity_pct=round(similarity, 2),
                )
            )
        if len(best) > limit * 5:
            best.sort(key=lambda item: (-item.similarity_pct, item.end_date, item.instrument_id))
            best = best[:limit]

    while batch := cursor.fetchmany(4096):
        for row in batch:
            bar = _to_bar(row)
            if current_id is not None and bar.instrument_id != current_id:
                score_group(group)
                group = []
            current_id = bar.instrument_id
            if group and bar.session_rank != group[-1].session_rank - 1:
                group = [bar]
            else:
                group.append(bar)
    if group:
        score_group(group)

    best.sort(key=lambda item: (-item.similarity_pct, item.end_date, item.instrument_id))
    return PatternMatchResult(
        sample_id=sample_id,
        sample_label=sample_label,
        sample_instrument_id=sample_instrument,
        sample_trade_date=sample_date,
        asof=asof.astimezone(UTC),
        window_sessions=20,
        candidates_scanned=scanned,
        matches=tuple(best[:limit]),
    )
