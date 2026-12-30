"""Point-in-time multi-period sector rotation ranking and stage classification."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

import duckdb

from agu.index_regime import calculate_index_regime

ALLOWED_SECTOR_SORT_KEYS = frozenset(
    {
        "return_5d_pct",
        "return_1d_pct",
        "return_10d_pct",
        "return_20d_pct",
        "rs_5d_pct",
        "rank_change",
    }
)


@dataclass(frozen=True, slots=True)
class SectorRotationEntry:
    sector_id: str
    sector_name: str
    sector_type: str
    latest_trade_date: date | None
    latest_close: Decimal | None
    return_1d_pct: float | None
    return_5d_pct: float | None
    return_10d_pct: float | None
    return_20d_pct: float | None
    rs_5d_pct: float | None
    rs_20d_pct: float | None
    turnover_ratio_5d: float | None
    rank_5d: int | None
    rank_20d: int | None
    rank_change: int | None
    rotation_stage: str
    member_count: int | None
    turnover_share_pct: float | None = None


@dataclass(frozen=True, slots=True)
class SectorRotationResult:
    trade_date: date
    asof: datetime
    benchmark_index_id: str | None
    sort_by: str
    sector_type: str | None
    items: tuple[SectorRotationEntry, ...]


def _pct_return(latest: Decimal | None, prior: Decimal | None) -> float | None:
    if latest is None or prior is None or prior == 0:
        return None
    return float((latest / prior - Decimal("1")) * 100)


def _rotation_stage(return_5d: float | None, return_20d: float | None) -> str:
    if return_5d is None or return_20d is None:
        return "insufficient_history"
    if return_5d >= 0 and return_20d >= 0:
        return "leading"
    if return_5d >= 0 and return_20d < 0:
        return "improving"
    if return_5d < 0 and return_20d >= 0:
        return "weakening"
    return "lagging"


def calculate_sector_rotation(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    *,
    asof: datetime,
    limit: int = 30,
    sector_type: str | None = None,
    sort_by: str = "return_5d_pct",
    benchmark_index_id: str | None = "000300.SH",
) -> SectorRotationResult:
    """Rank sectors using immutable point-in-time versioned sector data."""
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone offset")
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    normalized_sort = sort_by.strip()
    if normalized_sort not in ALLOWED_SECTOR_SORT_KEYS:
        allowed = ", ".join(sorted(ALLOWED_SECTOR_SORT_KEYS))
        raise ValueError(f"sort_by must be one of: {allowed}")
    normalized_type = (
        sector_type.strip().lower()
        if sector_type is not None and sector_type.strip()
        else None
    )
    normalized_benchmark = (
        benchmark_index_id.strip().upper()
        if benchmark_index_id is not None and benchmark_index_id.strip()
        else None
    )

    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    type_filter = "WHERE LOWER(s.sector_type) = ?" if normalized_type is not None else ""
    params: list[object] = [
        trade_date,
        cutoff,
        cutoff,
        cutoff,
        cutoff,
        cutoff,
        cutoff,
        trade_date,
        trade_date,
    ]
    if normalized_type is not None:
        params.append(normalized_type)

    rows = connection.execute(
        f"""
        WITH bar_candidates AS (
            SELECT *, COUNT(DISTINCT payload_hash) OVER (
                PARTITION BY sector_id, trade_date, source_asof
            ) AS version_conflicts
            FROM sector_daily_bar_versions
            WHERE trade_date <= ? AND source_asof <= ? AND ingested_at <= ?
        ),
        bar_versions AS (
            SELECT * FROM bar_candidates
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY sector_id, trade_date
                ORDER BY source_asof DESC, ingested_at DESC, source, payload_hash
            ) = 1
        ),
        bar_versions_unambiguous AS (
            SELECT * FROM bar_versions WHERE version_conflicts = 1
        ),
        ranked AS (
            SELECT sector_id, trade_date, close, turnover,
                   ROW_NUMBER() OVER (
                       PARTITION BY sector_id ORDER BY trade_date DESC
                   ) AS rn
            FROM bar_versions_unambiguous
        ),
        performance AS (
            SELECT sector_id,
                   MAX(trade_date) FILTER (WHERE rn = 1) AS latest_trade_date,
                   MAX(close) FILTER (WHERE rn = 1) AS latest_close,
                   MAX(close) FILTER (WHERE rn = 2) AS close_1d_ago,
                   MAX(close) FILTER (WHERE rn = 6) AS close_5d_ago,
                   MAX(close) FILTER (WHERE rn = 11) AS close_10d_ago,
                   MAX(close) FILTER (WHERE rn = 21) AS close_20d_ago,
                   MAX(turnover) FILTER (WHERE rn = 1) AS latest_turnover,
                   AVG(turnover) FILTER (WHERE rn BETWEEN 2 AND 6) AS avg_turnover_5d
            FROM ranked WHERE rn <= 21 GROUP BY sector_id
        ),
        sector_candidates AS (
            SELECT *, COUNT(DISTINCT payload_hash) OVER (
                PARTITION BY sector_id, source_asof
            ) AS version_conflicts
            FROM sector_master_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        sectors AS (
            SELECT * FROM sector_candidates WHERE version_conflicts = 1
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY sector_id
                ORDER BY source_asof DESC, ingested_at DESC, source, payload_hash
            ) = 1
        ),
        membership_candidates AS (
            SELECT *, COUNT(DISTINCT payload_hash) OVER (
                PARTITION BY sector_id, instrument_id, effective_from, source_asof
            ) AS version_conflicts
            FROM sector_membership_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        memberships AS (
            SELECT * FROM membership_candidates WHERE version_conflicts = 1
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY sector_id, instrument_id, effective_from
                ORDER BY source_asof DESC, ingested_at DESC, source, payload_hash
            ) = 1
        )
        SELECT s.sector_id, s.sector_name, s.sector_type,
               p.latest_trade_date, p.latest_close,
               p.close_1d_ago, p.close_5d_ago, p.close_10d_ago, p.close_20d_ago,
               p.latest_turnover, p.avg_turnover_5d,
               (SELECT COUNT(*) FROM memberships m
                WHERE m.sector_id = s.sector_id
                  AND m.effective_from <= ?
                  AND (m.effective_to IS NULL OR m.effective_to >= ?))
        FROM sectors s
        LEFT JOIN performance p ON p.sector_id = s.sector_id
        {type_filter}
        ORDER BY s.sector_id
        """,
        params,
    ).fetchall()

    bench_5d: float | None = None
    bench_20d: float | None = None
    if normalized_benchmark is not None:
        bench = calculate_index_regime(connection, normalized_benchmark, trade_date, asof=asof)
        bench_5d = bench.return_5d_pct
        bench_20d = bench.return_20d_pct

    raw_items: list[dict[str, object]] = []
    total_sector_turnover = sum(
        float(row[9]) for row in rows if row[9] is not None and float(row[9]) > 0
    )
    for row in rows:
        latest_close: Decimal | None = row[4]
        ret_1d = _pct_return(latest_close, row[5])
        ret_5d = _pct_return(latest_close, row[6])
        ret_10d = _pct_return(latest_close, row[7])
        ret_20d = _pct_return(latest_close, row[8])
        rs_5d = (ret_5d - bench_5d) if (ret_5d is not None and bench_5d is not None) else None
        rs_20d = (ret_20d - bench_20d) if (ret_20d is not None and bench_20d is not None) else None
        latest_to = row[9]
        avg_to_5d = row[10]
        turnover_ratio = (
            float(latest_to) / float(avg_to_5d)
            if latest_to is not None and avg_to_5d is not None and float(avg_to_5d) > 0
            else None
        )
        member_count = None if row[11] == 0 else int(row[11])
        turnover_share_pct = (
            round(float(latest_to) / total_sector_turnover * 100.0, 2)
            if latest_to is not None and float(latest_to) > 0 and total_sector_turnover > 0
            else None
        )
        raw_items.append(
            {
                "sector_id": str(row[0]),
                "sector_name": str(row[1]),
                "sector_type": str(row[2]),
                "latest_trade_date": row[3],
                "latest_close": latest_close,
                "return_1d_pct": ret_1d,
                "return_5d_pct": ret_5d,
                "return_10d_pct": ret_10d,
                "return_20d_pct": ret_20d,
                "rs_5d_pct": rs_5d,
                "rs_20d_pct": rs_20d,
                "turnover_ratio_5d": None if turnover_ratio is None else round(turnover_ratio, 4),
                "turnover_share_pct": turnover_share_pct,
                "rotation_stage": _rotation_stage(ret_5d, ret_20d),
                "member_count": member_count,
            }
        )

    ranked_5d = sorted(
        (item for item in raw_items if item["return_5d_pct"] is not None),
        key=lambda item: (-float(item["return_5d_pct"]), str(item["sector_id"])),
    )
    rank_5d_map = {str(item["sector_id"]): idx + 1 for idx, item in enumerate(ranked_5d)}

    ranked_20d = sorted(
        (item for item in raw_items if item["return_20d_pct"] is not None),
        key=lambda item: (-float(item["return_20d_pct"]), str(item["sector_id"])),
    )
    rank_20d_map = {str(item["sector_id"]): idx + 1 for idx, item in enumerate(ranked_20d)}

    entries: list[SectorRotationEntry] = []
    for item in raw_items:
        sector_id = str(item["sector_id"])
        r5 = rank_5d_map.get(sector_id)
        r20 = rank_20d_map.get(sector_id)
        rank_change = (r20 - r5) if (r5 is not None and r20 is not None) else None
        entries.append(
            SectorRotationEntry(
                sector_id=sector_id,
                sector_name=str(item["sector_name"]),
                sector_type=str(item["sector_type"]),
                latest_trade_date=item["latest_trade_date"],
                latest_close=item["latest_close"],
                return_1d_pct=item["return_1d_pct"],
                return_5d_pct=item["return_5d_pct"],
                return_10d_pct=item["return_10d_pct"],
                return_20d_pct=item["return_20d_pct"],
                rs_5d_pct=item["rs_5d_pct"],
                rs_20d_pct=item["rs_20d_pct"],
                turnover_ratio_5d=item["turnover_ratio_5d"],
                rank_5d=r5,
                rank_20d=r20,
                rank_change=rank_change,
                rotation_stage=str(item["rotation_stage"]),
                member_count=item["member_count"],
                turnover_share_pct=item["turnover_share_pct"],
            )
        )

    entries.sort(
        key=lambda entry: (
            getattr(entry, normalized_sort) is None,
            -(float(getattr(entry, normalized_sort)) if getattr(entry, normalized_sort) is not None
              else 0.0),
            entry.sector_id,
        )
    )
    return SectorRotationResult(
        trade_date=trade_date,
        asof=cutoff,
        benchmark_index_id=normalized_benchmark,
        sort_by=normalized_sort,
        sector_type=normalized_type,
        items=tuple(entries[:limit]),
    )
