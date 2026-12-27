"""Personal chart-sample preference profile and full-market OHLCV pattern scanner."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

import duckdb

from agu.pattern_matching import PatternBar, _similarity, _to_bar, _window_signature

_LIMITATIONS = (
    "Preference scores compare normalized 20-session OHLCV shapes against user-labelled "
    "daily chart samples; descriptive similarity only, not a return forecast.",
    "Image-only samples without linked instrument_id/trade_date or 21 consecutive local "
    "OHLCV bars are tracked as unusable and excluded from scoring.",
)


@dataclass(frozen=True, slots=True)
class SampleProfileSummary:
    total_samples: int
    preferred_samples: int
    rejected_samples: int
    neutral_samples: int
    usable_preferred_signatures: int
    usable_rejected_signatures: int
    unusable_sample_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PatternPreferenceMatch:
    instrument_id: str
    name: str
    exchange: str
    start_date: date
    end_date: date
    best_preferred_similarity_pct: float | None
    best_preferred_sample_id: str | None
    best_rejected_similarity_pct: float | None
    best_rejected_sample_id: str | None
    preference_score: float


@dataclass(frozen=True, slots=True)
class PatternPreferenceScanResult:
    trade_date: date
    asof: datetime
    window_sessions: int
    profile: SampleProfileSummary
    candidates_scanned: int
    matches: tuple[PatternPreferenceMatch, ...]
    warnings: tuple[str, ...]
    limitations: tuple[str, ...] = _LIMITATIONS


def _build_sample_signature(
    connection: duckdb.DuckDBPyConnection,
    *,
    instrument_id: str,
    sample_date: date,
    cutoff: datetime,
) -> tuple[float, ...] | None:
    rows = connection.execute(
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
            WHERE instrument_id = ?
              AND trade_date <= ?
              AND source_asof <= ?
              AND ingested_at <= ?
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
            WHERE instrument_id = ?
              AND source_asof <= ?
              AND ingested_at <= ?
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
            WHERE trade_date <= ?
              AND source_asof <= ?
              AND ingested_at <= ?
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
        ORDER BY b.trade_date DESC
        LIMIT 21
        """,
        [
            instrument_id,
            sample_date,
            cutoff,
            cutoff,
            instrument_id,
            cutoff,
            cutoff,
            sample_date,
            cutoff,
            cutoff,
            sample_date,
        ],
    ).fetchall()
    if len(rows) != 21:
        return None
    rows.reverse()
    bars = [_to_bar(row) for row in rows]
    return _window_signature(bars)


def scan_market_by_pattern_preferences(
    connection: duckdb.DuckDBPyConnection,
    *,
    trade_date: date,
    asof: datetime,
    limit: int = 20,
    min_preferred_similarity_pct: float = 0.0,
    exchanges: Sequence[str] | None = None,
) -> PatternPreferenceScanResult:
    """Rank current 20-session stock shapes against preferred vs rejected chart samples."""
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone offset")
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if not 0.0 <= min_preferred_similarity_pct <= 100.0:
        raise ValueError("min_preferred_similarity_pct must be between 0 and 100")

    allowed_exchanges: list[str] | None = None
    if exchanges is not None:
        allowed_exchanges = sorted(
            {ex.strip().upper() for ex in exchanges if ex and ex.strip()}
        )
        if not allowed_exchanges:
            raise ValueError("exchanges must contain at least one exchange")

    asof_utc = asof.astimezone(UTC)
    cutoff = asof_utc.replace(tzinfo=None)
    sample_rows = connection.execute(
        """
        SELECT sample_id, instrument_id, trade_date, timeframe, label
        FROM chart_samples
        ORDER BY created_at DESC
        """
    ).fetchall()

    preferred_sigs: list[tuple[str, tuple[float, ...]]] = []
    rejected_sigs: list[tuple[str, tuple[float, ...]]] = []
    unusable_ids: list[str] = []
    preferred_count = 0
    rejected_count = 0
    neutral_count = 0

    for sample_id, inst_id, s_date, timeframe, label in sample_rows:
        if label == "preferred":
            preferred_count += 1
        elif label == "rejected":
            rejected_count += 1
        else:
            neutral_count += 1
            continue

        if (
            not inst_id
            or s_date is None
            or timeframe != "daily"
            or s_date > cutoff.date()
        ):
            unusable_ids.append(str(sample_id))
            continue

        sig = _build_sample_signature(
            connection,
            instrument_id=str(inst_id),
            sample_date=s_date,
            cutoff=cutoff,
        )
        if sig is None:
            unusable_ids.append(str(sample_id))
            continue
        if label == "preferred":
            preferred_sigs.append((str(sample_id), sig))
        else:
            rejected_sigs.append((str(sample_id), sig))

    profile = SampleProfileSummary(
        total_samples=len(sample_rows),
        preferred_samples=preferred_count,
        rejected_samples=rejected_count,
        neutral_samples=neutral_count,
        usable_preferred_signatures=len(preferred_sigs),
        usable_rejected_signatures=len(rejected_sigs),
        unusable_sample_ids=tuple(unusable_ids),
    )
    warnings: list[str] = []
    if not preferred_sigs:
        warnings.append("no_usable_preferred_samples_with_ohlcv")
        return PatternPreferenceScanResult(
            trade_date=trade_date,
            asof=asof_utc,
            window_sessions=20,
            profile=profile,
            candidates_scanned=0,
            matches=(),
            warnings=tuple(warnings),
        )

    exchange_filter = ""
    params: list[object] = [trade_date, cutoff, cutoff, cutoff, cutoff, trade_date, cutoff, cutoff]
    if allowed_exchanges is not None:
        exchange_filter = "\n              AND i.exchange IN (SELECT UNNEST(?))"
        params.append(allowed_exchanges)
    params.append(trade_date)

    rows = connection.execute(
        f"""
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
            WHERE trade_date <= ? AND source_asof <= ? AND ingested_at <= ?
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
            WHERE trade_date <= ? AND source_asof <= ? AND ingested_at <= ?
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
        ),
        joined AS (
            SELECT b.instrument_id, i.name, i.exchange, b.trade_date,
                   c.session_rank, b.open, b.high, b.low, b.close, b.volume,
                   ROW_NUMBER() OVER (
                       PARTITION BY b.instrument_id ORDER BY b.trade_date DESC
                   ) AS bar_rn
            FROM bar_snapshot b
            JOIN master_snapshot i ON i.instrument_id = b.instrument_id
            JOIN ranked_sessions c
              ON c.exchange = i.exchange AND c.trade_date = b.trade_date
            WHERE i.instrument_type = 'stock'{exchange_filter}
        )
        SELECT instrument_id, name, exchange, trade_date,
               session_rank, open, high, low, close, volume
        FROM joined
        WHERE bar_rn <= 21
        ORDER BY instrument_id, trade_date ASC
        """,
        params,
    ).fetchall()

    grouped: dict[str, list[PatternBar]] = {}
    for row in rows:
        bar = _to_bar(row)
        grouped.setdefault(bar.instrument_id, []).append(bar)

    candidates_scanned = 0
    matches: list[PatternPreferenceMatch] = []
    for bars in grouped.values():
        sig = _window_signature(bars)
        if sig is None:
            continue
        candidates_scanned += 1
        best_pref_id: str | None = None
        best_pref_sim = -1.0
        for s_id, s_sig in preferred_sigs:
            sim = _similarity(sig, s_sig)
            if sim > best_pref_sim:
                best_pref_sim = sim
                best_pref_id = s_id

        if best_pref_sim < min_preferred_similarity_pct:
            continue

        best_rej_id: str | None = None
        best_rej_sim = 0.0
        for s_id, s_sig in rejected_sigs:
            sim = _similarity(sig, s_sig)
            if sim > best_rej_sim:
                best_rej_sim = sim
                best_rej_id = s_id

        net_score = round(best_pref_sim - best_rej_sim, 2)
        matches.append(
            PatternPreferenceMatch(
                instrument_id=bars[-1].instrument_id,
                name=bars[-1].name,
                exchange=bars[-1].exchange,
                start_date=bars[1].trade_date,
                end_date=bars[-1].trade_date,
                best_preferred_similarity_pct=round(best_pref_sim, 2),
                best_preferred_sample_id=best_pref_id,
                best_rejected_similarity_pct=(
                    round(best_rej_sim, 2) if rejected_sigs else None
                ),
                best_rejected_sample_id=best_rej_id,
                preference_score=net_score,
            )
        )

    matches.sort(
        key=lambda item: (
            -item.preference_score,
            -(item.best_preferred_similarity_pct or 0.0),
            item.instrument_id,
        )
    )
    return PatternPreferenceScanResult(
        trade_date=trade_date,
        asof=asof_utc,
        window_sessions=20,
        profile=profile,
        candidates_scanned=candidates_scanned,
        matches=tuple(matches[:limit]),
        warnings=tuple(warnings),
    )
