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
)
from agu.providers.fqgate import (
    FQGATE_ATTRIBUTION,
    FQGATE_PROVIDER_ID,
    FqgateError,
    FqgateMarketDataProvider,
    FqgateSettings,
)
from agu.quality import daily_bar_coverage_report, daily_bar_quality_report
from agu.storage import open_database

_SHANGHAI_TZ = timezone(timedelta(hours=8))


def _split_csv_arg(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip().upper() for item in value.split(",") if item.strip()]


def _build_settings(args: argparse.Namespace) -> FqgateSettings:
    base = FqgateSettings.from_env()
    return FqgateSettings(
        enabled=True if args.enable_fqgate else base.enabled,
        base_url=args.base_url or base.base_url,
        timeout_seconds=base.timeout_seconds,
        min_interval_ms=base.min_interval_ms,
        max_retries=base.max_retries,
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
    parser.add_argument("--instruments", default=None, help="Comma-separated stock IDs")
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
    index_ids = _split_csv_arg(args.indices)
    if not (instrument_ids or args.from_master or index_ids or args.coverage_report):
        raise SystemExit(
            "Select an action: --check-health, --search, --instruments, --from-master, "
            "--indices, or --coverage-report."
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

    needs_write = bool(instrument_ids or args.from_master or index_ids)
    if needs_write:
        free_bytes, required_free = _check_disk_reserve(settings)
        output["free_bytes_before_sync"] = free_bytes
        output["required_free_bytes"] = required_free

    prefix = args.batch_id_prefix or datetime.now(UTC).strftime("fqgate-%Y%m%dT%H%M%SZ")
    connection = open_database(settings, read_only=not needs_write)
    try:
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
                repair_res = repair_missing_daily_bars(
                    connection,
                    provider,
                    instrument_ids,
                    start_date=start_date,
                    end_date=end_date,
                    batch_id_prefix=f"{prefix}-repair",
                )
                output["gap_repair"] = {
                    **asdict(repair_res),
                    "batch_ids": list(repair_res.batch_ids),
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
