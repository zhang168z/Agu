"""Strict event-date point-in-time instrument universe resolution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone


@dataclass(frozen=True, slots=True)
class UniverseMember:
    instrument_id: str
    symbol: str
    exchange: str
    name: str
    status: str
    listing_date: date
    delist_date: date | None
    board: str
    security_status: str
    classification_effective_from: date


@dataclass(frozen=True, slots=True)
class PointInTimeUniverse:
    trade_date: date
    asof: datetime
    members: tuple[UniverseMember, ...]
    master_snapshot_count: int
    ambiguous_master_count: int
    delisted_count: int
    inactive_status_count: int
    not_yet_listed_count: int
    unknown_listing_date_count: int
    listing_date_conflict_count: int
    unclassified_count: int
    ambiguous_classification_count: int

    @property
    def eligible_count(self) -> int:
        return len(self.members)

    @property
    def classification_coverage_pct(self) -> float | None:
        denominator = (
            self.master_snapshot_count
            - self.ambiguous_master_count
            - self.delisted_count
            - self.inactive_status_count
            - self.not_yet_listed_count
            - self.unknown_listing_date_count
            - self.listing_date_conflict_count
        )
        if denominator <= 0:
            return None
        return round(self.eligible_count / denominator * 100.0, 4)


def resolve_point_in_time_universe(
    connection,
    *,
    trade_date: date,
    asof: datetime,
    decision_session: date | None = None,
) -> PointInTimeUniverse:
    """Resolve listed stocks using only source and ingestion versions known by asof.

    asof must be timezone-aware and no later than the event date, unless an
    explicit next-session decision date is supplied. In that case, the cutoff
    must be no later than 09:00 Asia/Shanghai on that decision date; callers
    must separately verify that the next session was known and open.
    Missing or ambiguous exchange-calendar coverage blocks the entire result.
    Instruments with unknown listing dates or classifications are excluded and
    counted rather than silently treated as eligible.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if decision_session is None:
        if asof.date() > trade_date:
            raise ValueError("asof must be on or before trade_date")
    else:
        if decision_session <= trade_date:
            raise ValueError("decision_session must be after trade_date")
        preopen_cutoff = datetime.combine(
            decision_session,
            time(9, 0),
            tzinfo=timezone(timedelta(hours=8)),
        )
        if asof > preopen_cutoff:
            raise ValueError(
                "asof must be no later than 09:00 Asia/Shanghai on decision_session"
            )
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)

    cursor = connection.execute(
        """
        WITH master_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, source_asof
                   ) AS master_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS master_rank
            FROM instrument_master_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        master_latest AS (
            SELECT * FROM master_ranked WHERE master_rank = 1
        ),
        calendar_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY exchange, trade_date, source_asof
                   ) AS calendar_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS calendar_rank
            FROM trade_calendar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        calendar_latest AS (
            SELECT * FROM calendar_ranked WHERE calendar_rank = 1
        ),
        classification_ranked AS (
            SELECT *,
                   COUNT(DISTINCT concat_ws(
                       '|',
                       exchange,
                       board,
                       security_status,
                       COALESCE(CAST(listing_date AS VARCHAR), ''),
                       COALESCE(CAST(effective_to AS VARCHAR), '')
                   )) OVER (
                       PARTITION BY instrument_id, effective_from, source_asof
                   ) AS classification_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id
                       ORDER BY effective_from DESC, source_asof DESC,
                                ingested_at DESC, source
                   ) AS classification_rank
            FROM instrument_classifications
            WHERE source_asof <= ? AND ingested_at <= ?
              AND effective_from <= ?
              AND (effective_to IS NULL OR effective_to >= ?)
        ),
        classification_latest AS (
            SELECT * FROM classification_ranked WHERE classification_rank = 1
        )
        SELECT
            m.instrument_id,
            m.symbol,
            m.exchange,
            m.name,
            m.status,
            m.list_date,
            m.delist_date,
            m.master_variants,
            cal.is_open,
            cal.calendar_variants,
            cls.board,
            cls.security_status,
            cls.listing_date,
            cls.effective_from,
            cls.classification_variants
        FROM master_latest m
        LEFT JOIN calendar_latest cal
          ON cal.exchange = m.exchange AND cal.trade_date = ?
        LEFT JOIN classification_latest cls
          ON cls.instrument_id = m.instrument_id
        WHERE m.instrument_type = 'stock'
        ORDER BY m.instrument_id
        """,
        [
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            trade_date,
            trade_date,
            trade_date,
        ],
    )

    members: list[UniverseMember] = []
    master_snapshot_count = 0
    ambiguous_master_count = 0
    delisted_count = 0
    inactive_status_count = 0
    not_yet_listed_count = 0
    unknown_listing_date_count = 0
    listing_date_conflict_count = 0
    unclassified_count = 0
    ambiguous_classification_count = 0
    missing_calendar_exchanges: set[str] = set()
    closed_exchanges: set[str] = set()

    while rows := cursor.fetchmany(1024):
        for row in rows:
            master_snapshot_count += 1
            (
                instrument_id,
                symbol,
                exchange,
                name,
                status,
                master_listing_date,
                delist_date,
                master_variants,
                calendar_is_open,
                calendar_variants,
                board,
                security_status,
                classification_listing_date,
                classification_effective_from,
                classification_variants,
            ) = row

            if int(master_variants) != 1:
                ambiguous_master_count += 1
                continue
            normalized_status = str(status).strip().casefold()
            if normalized_status in {"delisted", "退市", "已退市"}:
                delisted_count += 1
                continue
            if normalized_status in {
                "inactive",
                "terminated",
                "terminated_listing",
                "终止上市",
                "已终止上市",
            }:
                inactive_status_count += 1
                continue
            if delist_date is not None and delist_date < trade_date:
                delisted_count += 1
                continue

            classification_is_ambiguous = (
                classification_variants is not None
                and int(classification_variants) != 1
            )
            if classification_is_ambiguous:
                ambiguous_classification_count += 1
                classification_listing_date = None
                board = None
                security_status = None
                classification_effective_from = None
            if (
                not classification_is_ambiguous
                and master_listing_date is not None
                and classification_listing_date is not None
                and master_listing_date != classification_listing_date
            ):
                listing_date_conflict_count += 1
                continue
            listing_date = (
                master_listing_date
                if master_listing_date is not None
                else classification_listing_date
            )
            if listing_date is None:
                unknown_listing_date_count += 1
                continue
            if listing_date > trade_date:
                not_yet_listed_count += 1
                continue

            if calendar_is_open is None or int(calendar_variants or 0) != 1:
                missing_calendar_exchanges.add(exchange)
                continue
            if not calendar_is_open:
                closed_exchanges.add(exchange)
                continue

            if board is None or classification_is_ambiguous:
                unclassified_count += 1
                continue

            members.append(
                UniverseMember(
                    instrument_id=instrument_id,
                    symbol=symbol,
                    exchange=exchange,
                    name=name,
                    status=status,
                    listing_date=listing_date,
                    delist_date=delist_date,
                    board=board,
                    security_status=security_status,
                    classification_effective_from=classification_effective_from,
                )
            )

    if master_snapshot_count == 0:
        raise LookupError("no timestamped instrument-master snapshots are available by asof")
    if missing_calendar_exchanges:
        exchanges = ", ".join(sorted(missing_calendar_exchanges))
        raise LookupError(
            f"missing or ambiguous point-in-time calendar coverage for: {exchanges}"
        )
    if closed_exchanges:
        exchanges = ", ".join(sorted(closed_exchanges))
        raise ValueError(f"trade_date is not an open session for: {exchanges}")

    return PointInTimeUniverse(
        trade_date=trade_date,
        asof=asof.astimezone(UTC),
        members=tuple(members),
        master_snapshot_count=master_snapshot_count,
        ambiguous_master_count=ambiguous_master_count,
        delisted_count=delisted_count,
        inactive_status_count=inactive_status_count,
        not_yet_listed_count=not_yet_listed_count,
        unknown_listing_date_count=unknown_listing_date_count,
        listing_date_conflict_count=listing_date_conflict_count,
        unclassified_count=unclassified_count,
        ambiguous_classification_count=ambiguous_classification_count,
    )
