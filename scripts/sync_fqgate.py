"""CLI workflow for local loopback FQGate V2 health probes and incremental sync."""

from __future__ import annotations

import argparse
import json
import shutil
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from agu.config import Settings
from agu.provider_sync import (
    MAX_SYNC_INSTRUMENTS,
    repair_missing_daily_bars,
    sync_provider_daily_bars,
    sync_provider_index_bars,
    sync_provider_instruments,
    sync_provider_trading_calendar,
)
from agu.providers.fqgate import (
    FQGATE_ATTRIBUTION,
    FQGATE_PROVIDER_ID,
    FqgateError,
    FqgateMarketDataProvider,
    FqgateSettings,
)
from agu.quality import daily_bar_coverage_report, daily_bar_quality_report
from agu.storage import open_database, open_database_with_retry

_SHANGHAI_TZ = timezone(timedelta(hours=8))


def _split_csv_arg(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip().upper() for item in value.split(",") if item.strip()]


def _load_instruments_file(path_value: str) -> list[str]:
    from pathlib import Path

    path = Path(path_value).expanduser().resolve()
    if not path.is_file():
        raise SystemExit(f"--instruments-file not found: {path}")
    items: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            items.append(line.upper())
    return list(dict.fromkeys(items))


def _build_settings(args: argparse.Namespace) -> FqgateSettings:
    base = FqgateSettings.from_env()
    return FqgateSettings(
        enabled=True if args.enable_fqgate else base.enabled,
        base_url=args.base_url or base.base_url,
        timeout_seconds=base.timeout_seconds,
        min_interval_ms=base.min_interval_ms,
        max_retries=base.max_retries,
        quote_batch_size=base.quote_batch_size,
        instance_id=base.instance_id,
        reviewed_at=base.reviewed_at,
    )


def _check_disk_reserve(settings: Settings) -> tuple[int, int]:
    required_free = settings.min_free_disk_gb * 1024**3 + 1024**3
    free_bytes = shutil.disk_usage(settings.data_dir).free
    if free_bytes < required_free:
        raise SystemExit(
            "Insufficient disk reserve for FQGate sync: "
            f"free={free_bytes} bytes, required={required_free} bytes "
            f"(reserve={settings.min_free_disk_gb} GB plus 1 GB headroom)."
        )
    return free_bytes, required_free


def _load_master_stock_ids(connection, limit: int) -> list[str]:
    rows = connection.execute(
        """
        SELECT instrument_id
        FROM instrument_master
        WHERE instrument_type = 'stock' AND exchange IN ('SH', 'SZ')
        ORDER BY instrument_id
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    return [str(row[0]).upper() for row in rows]


def _default_end_date() -> date:
    return datetime.now(_SHANGHAI_TZ).date()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Probe local FQGate V2 and run bounded incremental market-data sync."
    )
    parser.add_argument("--check-health", action="store_true")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--enable-fqgate", action="store_true")
    parser.add_argument("--quote", default=None, help="Comma-separated IDs for quote smoke test")
    parser.add_argument("--search", default=None, help="Search instruments via FQGate V2")
    parser.add_argument("--sync-instruments", action="store_true")
    parser.add_argument(
        "--catalogs",
        default="mainland_stock,beijing_stock",
        help="Comma-separated catalogs for --sync-instruments",
    )
    parser.add_argument("--sync-calendar", action="store_true")
    parser.add_argument(
        "--exchanges",
        default="SH,SZ",
        help="Comma-separated exchanges for --sync-calendar",
    )
    parser.add_argument("--instruments", default=None, help="Comma-separated stock IDs")
    parser.add_argument(
        "--instruments-file",
        default=None,
        help="Path to text file containing one SYMBOL.EXCHANGE per line (# comments allowed)",
    )
    parser.add_argument("--from-master", action="store_true")
    parser.add_argument("--max-instruments", type=int, default=200)
    parser.add_argument("--indices", default=None, help="Comma-separated index IDs")
    parser.add_argument("--start-date", default=None, help="ISO YYYY-MM-DD start date")
    parser.add_argument("--end-date", default=None, help="ISO YYYY-MM-DD end date")
    parser.add_argument("--repair-gaps", action="store_true")
    parser.add_argument("--coverage-report", action="store_true")
    parser.add_argument("--recheck-checkpoint-date", action="store_true")
    parser.add_argument("--batch-id-prefix", default=None)
    args = parser.parse_args()

    if not 1 <= args.max_instruments <= MAX_SYNC_INSTRUMENTS:
        raise SystemExit(f"--max-instruments must be between 1 and {MAX_SYNC_INSTRUMENTS}")

    fqgate_settings = _build_settings(args)
    provider = FqgateMarketDataProvider(fqgate_settings)
    output: dict[str, Any] = {
        "provider_id": FQGATE_PROVIDER_ID,
        "base_url": fqgate_settings.base_url,
        "enabled": fqgate_settings.enabled,
        "attribution": FQGATE_ATTRIBUTION,
    }

    if args.check_health:
        try:
            health = provider.check_health()
            output["health"] = {
                "ready": health.ready,
                "status": health.status,
                "checked_at": health.checked_at.isoformat(),
            }
        except FqgateError as exc:
            output["health"] = {
                "ready": False,
                "status": "unavailable",
                "error": str(exc),
            }
        if args.quote:
            quote_ids = _split_csv_arg(args.quote)
            try:
                quotes = provider.fetch_realtime_quotes(quote_ids)
                output["quotes"] = [
                    {
                        "instrument_id": q.instrument_id,
                        "security_name": q.security_name,
                        "latest": None if q.latest is None else str(q.latest),
                        "previous_close": (
                            None if q.previous_close is None else str(q.previous_close)
                        ),
                        "volume": q.volume,
                        "source_asof": q.source_asof.isoformat(),
                    }
                    for q in quotes
                ]
            except (FqgateError, ValueError) as exc:
                output["quotes_error"] = str(exc)
        print(json.dumps(output, ensure_ascii=False))
        return 0

    if args.search:
        matches = provider.search_instruments(args.search)
        output["search_query"] = args.search
        output["matches"] = [asdict(item) for item in matches]
        print(json.dumps(output, ensure_ascii=False))
        return 0

    instrument_ids = _split_csv_arg(args.instruments)
    if args.instruments_file:
        instrument_ids = list(
            dict.fromkeys([*instrument_ids, *_load_instruments_file(args.instruments_file)])
        )
    index_ids = _split_csv_arg(args.indices)
    if not (
        args.sync_instruments
        or args.sync_calendar
        or instrument_ids
        or args.from_master
        or index_ids
        or args.coverage_report
    ):
        raise SystemExit(
            "Select an action: --check-health, --search, --sync-instruments, "
            "--sync-calendar, --instruments, --from-master, --indices, or --coverage-report."
        )

    end_date = date.fromisoformat(args.end_date) if args.end_date else _default_end_date()
    start_date = (
        date.fromisoformat(args.start_date)
        if args.start_date
        else end_date - timedelta(days=30)
    )
    if start_date > end_date:
        raise SystemExit("--start-date must not be after --end-date")

    settings = Settings.from_env()
    database_path = settings.data_dir / "agu.duckdb"
    if not database_path.is_file():
        raise SystemExit(
            f"Database does not exist: {database_path}. "
            "Run scripts/Initialize-Storage.ps1 first."
        )

    needs_write = bool(
        args.sync_instruments
        or args.sync_calendar
        or instrument_ids
        or args.from_master
        or index_ids
    )
    if needs_write:
        free_bytes, required_free = _check_disk_reserve(settings)
        output["free_bytes_before_sync"] = free_bytes
        output["required_free_bytes"] = required_free

    prefix = args.batch_id_prefix or datetime.now(UTC).strftime("fqgate-%Y%m%dT%H%M%SZ")
    connection = (
        open_database_with_retry(settings, read_only=False)
        if needs_write
        else open_database(settings, read_only=True)
    )
    try:
        if args.sync_calendar:
            exchanges = _split_csv_arg(args.exchanges)
            cal_res = sync_provider_trading_calendar(
                connection,
                provider,
                start_date=start_date,
                end_date=end_date,
                exchanges=exchanges,
                batch_id_prefix=prefix,
            )
            output["trading_calendar_sync"] = asdict(cal_res)

        if args.sync_instruments:
            catalogs = [c.strip().lower() for c in args.catalogs.split(",") if c.strip()]
            inst_res = sync_provider_instruments(
                connection,
                provider,
                catalogs=catalogs,
                batch_id_prefix=prefix,
            )
            output["instruments_sync"] = asdict(inst_res)

        if args.from_master:
            master_ids = _load_master_stock_ids(connection, args.max_instruments)
            instrument_ids = list(dict.fromkeys([*instrument_ids, *master_ids]))
            if not instrument_ids:
                raise SystemExit(
                    "No SH/SZ stock records found in instrument_master. "
                    "Import reference data or pass --instruments explicitly."
                )

        if instrument_ids:
            sync_res = sync_provider_daily_bars(
                connection,
                provider,
                instrument_ids,
                start_date=start_date,
                end_date=end_date,
                batch_id_prefix=prefix,
                recheck_checkpoint_date=args.recheck_checkpoint_date,
            )
            output["daily_bars_sync"] = {
                **asdict(sync_res),
                "batch_ids": list(sync_res.batch_ids),
            }
            if args.repair_gaps:
                cal_exchanges = {
                    str(row[0]).upper()
                    for row in connection.execute(
                        "SELECT DISTINCT exchange FROM trade_calendar WHERE is_open = TRUE"
                    ).fetchall()
                }
                repair_ids = [
                    inst_id
                    for inst_id in instrument_ids
                    if "." in inst_id and inst_id.rsplit(".", 1)[1].upper() in cal_exchanges
                ]
                skipped_no_calendar = [
                    inst_id for inst_id in instrument_ids if inst_id not in repair_ids
                ]
                if repair_ids:
                    repair_res = repair_missing_daily_bars(
                        connection,
                        provider,
                        repair_ids,
                        start_date=start_date,
                        end_date=end_date,
                        batch_id_prefix=f"{prefix}-repair",
                    )
                    output["gap_repair"] = {
                        **asdict(repair_res),
                        "batch_ids": list(repair_res.batch_ids),
                        "skipped_no_calendar_instruments": skipped_no_calendar,
                    }
                else:
                    output["gap_repair"] = {
                        "provider_id": FQGATE_PROVIDER_ID,
                        "requested_instruments": 0,
                        "detected_ranges": 0,
                        "attempted_ranges": 0,
                        "detected_missing_sessions": 0,
                        "rows_repaired": 0,
                        "remaining_missing_sessions": 0,
                        "batch_ids": [],
                        "skipped_no_calendar_instruments": skipped_no_calendar,
                    }

        if index_ids:
            idx_res = sync_provider_index_bars(
                connection,
                provider,
                index_ids,
                start_date=start_date,
                end_date=end_date,
                batch_id_prefix=prefix,
                recheck_checkpoint_date=args.recheck_checkpoint_date,
            )
            output["index_bars_sync"] = {
                **asdict(idx_res),
                "batch_ids": list(idx_res.batch_ids),
            }

        if args.coverage_report:
            quality = daily_bar_quality_report(connection)
            coverage = daily_bar_coverage_report(
                connection,
                source=FQGATE_PROVIDER_ID,
                start_date=start_date,
                end_date=end_date,
            )
            output["quality_report"] = quality.to_dict()
            output["coverage_report"] = coverage.to_dict()
    finally:
        connection.close()

    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
