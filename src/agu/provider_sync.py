"""Incremental provider sync with durable checkpoints and missing-session gap repair."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import duckdb

from agu.checkpoints import get_checkpoint, save_checkpoint
from agu.index_data import import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.providers.base import MarketDataProvider
from agu.reference_data import (
    ReferenceImportResult,
    import_instruments,
    import_trading_calendar,
)

MAX_SYNC_INSTRUMENTS = 1_000


@dataclass(frozen=True, slots=True)
class ProviderSyncResult:
    provider_id: str
    dataset: str
    requested_instruments: int
    synced_instruments: int
    skipped_up_to_date: int
    empty_instruments: int
    batches_committed: int
    rows_ingested: int
    batch_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MissingBarRange:
    instrument_id: str
    start_date: date
    end_date: date
    missing_sessions: int


@dataclass(frozen=True, slots=True)
class GapRepairResult:
    provider_id: str
    requested_instruments: int
    detected_ranges: int
    attempted_ranges: int
    detected_missing_sessions: int
    rows_repaired: int
    remaining_missing_sessions: int
    batch_ids: tuple[str, ...]


def _parse_date(value: date | str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date | str):
        raise ValueError("trade_date must be a date or ISO date string")
    return date.fromisoformat(value) if isinstance(value, str) else value


def _normalize_ids(identifiers: Sequence[str], *, label: str) -> list[str]:
    deduped = list(dict.fromkeys(item.strip().upper() for item in identifiers if item.strip()))
    if not deduped:
        raise ValueError(f"{label} cannot be empty")
    if len(deduped) > MAX_SYNC_INSTRUMENTS:
        raise ValueError(f"{label} is bounded to {MAX_SYNC_INSTRUMENTS} per sync run")
    return deduped


def _instrument_exchange(instrument_id: str) -> str:
    if "." not in instrument_id:
        raise ValueError(f"instrument_id must include exchange suffix: {instrument_id!r}")
    return instrument_id.rsplit(".", 1)[1].upper()


def _parse_checkpoint_date(cursor: str | None) -> date | None:
    if not cursor or not cursor.strip():
        return None
    text = cursor.strip()
    if len(text) == 8 and text.isdigit():
        return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    return date.fromisoformat(text)


def sync_provider_daily_bars(
    connection: duckdb.DuckDBPyConnection,
    provider: MarketDataProvider,
    instrument_ids: Sequence[str],
    *,
    start_date: date,
    end_date: date,
    batch_id_prefix: str = "sync",
    instrument_chunk_size: int = 50,
    ingest_batch_size: int = 5_000,
    use_checkpoints: bool = True,
    recheck_checkpoint_date: bool = False,
) -> ProviderSyncResult:
    """Incrementally fetch and atomically ingest daily bars using durable checkpoints.

    Checkpoints advance only after the corresponding ingestion batch commits, and
    only to the maximum observed ``trade_date`` for each instrument.
    """
    if not provider.terms.enabled:
        raise ValueError("provider must be explicitly enabled before sync")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    if not 1 <= instrument_chunk_size <= 200:
        raise ValueError("instrument_chunk_size must be between 1 and 200")
    if not 1 <= ingest_batch_size <= 50_000:
        raise ValueError("ingest_batch_size must be between 1 and 50000")
    prefix = batch_id_prefix.strip()
    if not prefix:
        raise ValueError("batch_id_prefix cannot be empty")

    provider_id = provider.terms.provider_id
    ids = _normalize_ids(instrument_ids, label="instrument_ids")
    grouped: dict[date, list[str]] = defaultdict(list)
    skipped_up_to_date = 0

    for inst_id in ids:
        effective_start = start_date
        if use_checkpoints:
            cursor = get_checkpoint(connection, provider_id, "daily_bars", scope_key=inst_id)
            cursor_date = _parse_checkpoint_date(cursor)
            if cursor_date is not None:
                candidate = (
                    cursor_date if recheck_checkpoint_date else cursor_date + timedelta(days=1)
                )
                effective_start = max(start_date, candidate)
        if effective_start > end_date:
            skipped_up_to_date += 1
            continue
        grouped[effective_start].append(inst_id)

    synced_instruments = 0
    empty_instruments = 0
    batches_committed = 0
    rows_ingested = 0
    batch_ids: list[str] = []
    chunk_seq = 0

    for eff_start in sorted(grouped):
        group_ids = grouped[eff_start]
        for offset in range(0, len(group_ids), instrument_chunk_size):
            chunk_ids = group_ids[offset : offset + instrument_chunk_size]
            chunk_seq += 1
            try:
                bars: list[DailyBar] = list(
                    provider.fetch_daily_bars(eff_start, end_date, chunk_ids)
                )
            except Exception:  # noqa: BLE001
                # Isolate bad instruments so one failure does not abort the whole chunk.
                bars = []
                for single_id in chunk_ids:
                    try:
                        bars.extend(provider.fetch_daily_bars(eff_start, end_date, [single_id]))
                    except Exception:  # noqa: BLE001
                        empty_instruments += 1
            max_date_by_id: dict[str, date] = {}
            for bar in bars:
                inst = bar.instrument_id.strip().upper()
                t_date = _parse_date(bar.trade_date)
                prev = max_date_by_id.get(inst)
                if prev is None or t_date > prev:
                    max_date_by_id[inst] = t_date

            if not bars:
                empty_instruments += len(chunk_ids)
                continue

            batch_id = f"{prefix}-bars-{eff_start.isoformat()}-{chunk_seq:04d}"
            result = ingest_daily_bars(
                connection,
                bars,
                source=provider_id,
                batch_id=batch_id,
                batch_size=ingest_batch_size,
            )
            batches_committed += 1
            rows_ingested += result.rows_processed
            batch_ids.append(batch_id)

            for inst_id in chunk_ids:
                max_date = max_date_by_id.get(inst_id)
                if max_date is None:
                    empty_instruments += 1
                    continue
                save_checkpoint(
                    connection,
                    provider_id,
                    "daily_bars",
                    max_date.isoformat(),
                    scope_key=inst_id,
                )
                synced_instruments += 1

    return ProviderSyncResult(
        provider_id=provider_id,
        dataset="daily_bars",
        requested_instruments=len(ids),
        synced_instruments=synced_instruments,
        skipped_up_to_date=skipped_up_to_date,
        empty_instruments=empty_instruments,
        batches_committed=batches_committed,
        rows_ingested=rows_ingested,
        batch_ids=tuple(batch_ids),
    )


def sync_provider_index_bars(
    connection: duckdb.DuckDBPyConnection,
    provider,
    index_ids: Sequence[str],
    *,
    start_date: date,
    end_date: date,
    batch_id_prefix: str = "sync-index",
    ingest_batch_size: int = 2_000,
    use_checkpoints: bool = True,
    recheck_checkpoint_date: bool = False,
) -> ProviderSyncResult:
    """Incrementally fetch and ingest index daily bars using durable checkpoints."""
    if not provider.terms.enabled:
        raise ValueError("provider must be explicitly enabled before sync")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    if not 1 <= ingest_batch_size <= 20_000:
        raise ValueError("ingest_batch_size must be between 1 and 20000")
    prefix = batch_id_prefix.strip()
    if not prefix:
        raise ValueError("batch_id_prefix cannot be empty")

    provider_id = provider.terms.provider_id
    ids = _normalize_ids(index_ids, label="index_ids")
    synced_instruments = 0
    skipped_up_to_date = 0
    empty_instruments = 0
    batches_committed = 0
    rows_ingested = 0
    batch_ids: list[str] = []

    for seq, index_id in enumerate(ids, start=1):
        effective_start = start_date
        if use_checkpoints:
            cursor = get_checkpoint(
                connection, provider_id, "index_daily_bars", scope_key=index_id
            )
            cursor_date = _parse_checkpoint_date(cursor)
            if cursor_date is not None:
                candidate = (
                    cursor_date if recheck_checkpoint_date else cursor_date + timedelta(days=1)
                )
                effective_start = max(start_date, candidate)
        if effective_start > end_date:
            skipped_up_to_date += 1
            continue

        bars = list(provider.fetch_index_bars(effective_start, end_date, [index_id]))
        if not bars:
            empty_instruments += 1
            continue

        batch_id = f"{prefix}-idx-{seq:04d}-{index_id}"
        count = import_index_bars(
            connection,
            bars,
            source=provider_id,
            batch_id=batch_id,
            batch_size=ingest_batch_size,
        )
        max_date = max(_parse_date(bar.trade_date) for bar in bars)
        save_checkpoint(
            connection,
            provider_id,
            "index_daily_bars",
            max_date.isoformat(),
            scope_key=index_id,
        )
        batches_committed += 1
        rows_ingested += count
        batch_ids.append(batch_id)
        synced_instruments += 1

    return ProviderSyncResult(
        provider_id=provider_id,
        dataset="index_daily_bars",
        requested_instruments=len(ids),
        synced_instruments=synced_instruments,
        skipped_up_to_date=skipped_up_to_date,
        empty_instruments=empty_instruments,
        batches_committed=batches_committed,
        rows_ingested=rows_ingested,
        batch_ids=tuple(batch_ids),
    )


def _resolve_open_sessions(
    connection: duckdb.DuckDBPyConnection,
    *,
    exchanges: Sequence[str],
    start_date: date,
    end_date: date,
    cutoff: datetime,
) -> dict[str, tuple[date, ...]]:
    has_versioned = int(
        connection.execute("SELECT COUNT(*) FROM trade_calendar_versions").fetchone()[0]
    ) > 0
    if has_versioned:
        rows = connection.execute(
            """
            WITH eligible AS (
                SELECT exchange, trade_date, is_open, source_asof, ingested_at, payload_hash
                FROM trade_calendar_versions
                WHERE exchange IN (SELECT UNNEST(?))
                  AND trade_date BETWEEN ? AND ?
                  AND source_asof <= ? AND ingested_at <= ?
            ),
            ranked AS (
                SELECT *,
                       COUNT(DISTINCT payload_hash) OVER (
                           PARTITION BY exchange, trade_date, source_asof
                       ) AS variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY exchange, trade_date
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM eligible
            )
            SELECT exchange, trade_date
            FROM ranked
            WHERE rn = 1 AND variants = 1 AND is_open = TRUE
            ORDER BY exchange, trade_date
            """,
            [list(exchanges), start_date, end_date, cutoff, cutoff],
        ).fetchall()
    else:
        rows = connection.execute(
            """
            SELECT exchange, trade_date
            FROM trade_calendar
            WHERE exchange IN (SELECT UNNEST(?))
              AND trade_date BETWEEN ? AND ?
              AND is_open = TRUE
            ORDER BY exchange, trade_date
            """,
            [list(exchanges), start_date, end_date],
        ).fetchall()

    sessions: dict[str, list[date]] = {}
    for exchange, trade_date in rows:
        sessions.setdefault(str(exchange), []).append(trade_date)
    return {exchange: tuple(dates) for exchange, dates in sessions.items()}


def _collapse_missing_ranges(
    instrument_id: str,
    open_sessions: Sequence[date],
    present_dates: set[date],
) -> list[MissingBarRange]:
    ranges: list[MissingBarRange] = []
    run_start: date | None = None
    run_end: date | None = None
    run_count = 0
    for session in open_sessions:
        if session not in present_dates:
            if run_start is None:
                run_start = session
            run_end = session
            run_count += 1
        elif run_start is not None and run_end is not None:
            ranges.append(
                MissingBarRange(
                    instrument_id=instrument_id,
                    start_date=run_start,
                    end_date=run_end,
                    missing_sessions=run_count,
                )
            )
            run_start = None
            run_end = None
            run_count = 0
    if run_start is not None and run_end is not None:
        ranges.append(
            MissingBarRange(
                instrument_id=instrument_id,
                start_date=run_start,
                end_date=run_end,
                missing_sessions=run_count,
            )
        )
    return ranges


def detect_missing_daily_bar_ranges(
    connection: duckdb.DuckDBPyConnection,
    instrument_ids: Sequence[str],
    *,
    source: str,
    start_date: date,
    end_date: date,
    asof: datetime | None = None,
) -> tuple[MissingBarRange, ...]:
    """Identify contiguous missing open-session ranges for each instrument."""
    normalized_source = source.strip()
    if not normalized_source:
        raise ValueError("source cannot be empty")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    effective_asof = datetime.now(UTC) if asof is None else asof
    if effective_asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = effective_asof.astimezone(UTC).replace(tzinfo=None)

    ids = _normalize_ids(instrument_ids, label="instrument_ids")
    exchanges = sorted({_instrument_exchange(inst_id) for inst_id in ids})
    sessions_by_exchange = _resolve_open_sessions(
        connection,
        exchanges=exchanges,
        start_date=start_date,
        end_date=end_date,
        cutoff=cutoff,
    )
    missing_exchanges = [ex for ex in exchanges if ex not in sessions_by_exchange]
    if missing_exchanges:
        raise LookupError(
            "missing exchange calendar sessions for: " + ", ".join(missing_exchanges)
        )

    master_rows = connection.execute(
        """
        SELECT instrument_id, list_date, delist_date
        FROM instrument_master
        WHERE instrument_id IN (SELECT UNNEST(?))
        """,
        [ids],
    ).fetchall()
    lifespan_by_id: dict[str, tuple[date | None, date | None]] = {
        str(row[0]): (row[1], row[2]) for row in master_rows
    }

    present_rows = connection.execute(
        """
        WITH eligible AS (
            SELECT instrument_id, trade_date, source_asof, payload_hash
            FROM daily_bar_versions
            WHERE source = ?
              AND instrument_id IN (SELECT UNNEST(?))
              AND trade_date BETWEEN ? AND ?
              AND source_asof <= ?
              AND ingested_at <= ?
        ),
        latest_ts AS (
            SELECT instrument_id, trade_date, MAX(source_asof) AS latest_asof
            FROM eligible
            GROUP BY instrument_id, trade_date
        ),
        latest_summary AS (
            SELECT e.instrument_id, e.trade_date, COUNT(DISTINCT e.payload_hash) AS variants
            FROM eligible e
            JOIN latest_ts t
              ON t.instrument_id = e.instrument_id
             AND t.trade_date = e.trade_date
             AND t.latest_asof = e.source_asof
            GROUP BY e.instrument_id, e.trade_date
        )
        SELECT instrument_id, trade_date
        FROM latest_summary
        WHERE variants = 1
        """,
        [normalized_source, ids, start_date, end_date, cutoff, cutoff],
    ).fetchall()
    present_by_id: dict[str, set[date]] = defaultdict(set)
    for inst_id, t_date in present_rows:
        present_by_id[str(inst_id)].add(t_date)

    all_ranges: list[MissingBarRange] = []
    for inst_id in ids:
        exchange = _instrument_exchange(inst_id)
        list_date, delist_date = lifespan_by_id.get(inst_id, (None, None))
        active_sessions = [
            d
            for d in sessions_by_exchange[exchange]
            if (list_date is None or d >= list_date)
            and (delist_date is None or d <= delist_date)
        ]
        all_ranges.extend(
            _collapse_missing_ranges(
                inst_id,
                active_sessions,
                present_by_id.get(inst_id, set()),
            )
        )
    return tuple(all_ranges)


def repair_missing_daily_bars(
    connection: duckdb.DuckDBPyConnection,
    provider: MarketDataProvider,
    instrument_ids: Sequence[str],
    *,
    start_date: date,
    end_date: date,
    batch_id_prefix: str = "repair",
    max_ranges: int = 200,
    ingest_batch_size: int = 5_000,
) -> GapRepairResult:
    """Detect and attempt to backfill contiguous missing open-session ranges."""
    if not provider.terms.enabled:
        raise ValueError("provider must be explicitly enabled before gap repair")
    if not 1 <= max_ranges <= 1_000:
        raise ValueError("max_ranges must be between 1 and 1000")
    prefix = batch_id_prefix.strip()
    if not prefix:
        raise ValueError("batch_id_prefix cannot be empty")

    provider_id = provider.terms.provider_id
    ids = _normalize_ids(instrument_ids, label="instrument_ids")
    detected = detect_missing_daily_bar_ranges(
        connection,
        ids,
        source=provider_id,
        start_date=start_date,
        end_date=end_date,
    )
    detected_missing_sessions = sum(item.missing_sessions for item in detected)
    to_attempt = detected[:max_ranges]
    rows_repaired = 0
    batch_ids: list[str] = []

    for seq, gap in enumerate(to_attempt, start=1):
        bars = list(
            provider.fetch_daily_bars(gap.start_date, gap.end_date, [gap.instrument_id])
        )
        if not bars:
            continue
        batch_id = (
            f"{prefix}-{gap.instrument_id}-{gap.start_date.isoformat()}-{seq:04d}"
        )
        result = ingest_daily_bars(
            connection,
            bars,
            source=provider_id,
            batch_id=batch_id,
            batch_size=ingest_batch_size,
        )
        rows_repaired += result.rows_processed
        batch_ids.append(batch_id)

    remaining = detect_missing_daily_bar_ranges(
        connection,
        ids,
        source=provider_id,
        start_date=start_date,
        end_date=end_date,
    )
    return GapRepairResult(
        provider_id=provider_id,
        requested_instruments=len(ids),
        detected_ranges=len(detected),
        attempted_ranges=len(to_attempt),
        detected_missing_sessions=detected_missing_sessions,
        rows_repaired=rows_repaired,
        remaining_missing_sessions=sum(item.missing_sessions for item in remaining),
        batch_ids=tuple(batch_ids),
    )


def sync_provider_instruments(
    connection: duckdb.DuckDBPyConnection,
    provider,
    *,
    catalogs: Sequence[str] = ("mainland_stock", "beijing_stock"),
    batch_id_prefix: str = "sync-inst",
    ingest_batch_size: int = 5_000,
) -> ReferenceImportResult:
    """Fetch and atomically import instrument master records from an enabled provider."""
    if not provider.terms.enabled:
        raise ValueError("provider must be explicitly enabled before instrument sync")
    prefix = batch_id_prefix.strip()
    if not prefix:
        raise ValueError("batch_id_prefix cannot be empty")
    rows = list(provider.fetch_instrument_catalog(catalogs=catalogs))
    return import_instruments(
        connection,
        rows,
        source=provider.terms.provider_id,
        batch_id=f"{prefix}-instruments",
        batch_size=ingest_batch_size,
    )


def sync_provider_trading_calendar(
    connection: duckdb.DuckDBPyConnection,
    provider,
    *,
    start_date: date,
    end_date: date,
    exchanges: Sequence[str] = ("SH", "SZ"),
    batch_id_prefix: str = "sync-cal",
    ingest_batch_size: int = 5_000,
) -> ReferenceImportResult:
    """Fetch and atomically import exchange trading sessions from an enabled provider."""
    if not provider.terms.enabled:
        raise ValueError("provider must be explicitly enabled before calendar sync")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    prefix = batch_id_prefix.strip()
    if not prefix:
        raise ValueError("batch_id_prefix cannot be empty")
    rows = list(
        provider.fetch_trading_calendar(start_date, end_date, exchanges=exchanges)
    )
    return import_trading_calendar(
        connection,
        rows,
        source=provider.terms.provider_id,
        batch_id=f"{prefix}-calendar",
        batch_size=ingest_batch_size,
    )
