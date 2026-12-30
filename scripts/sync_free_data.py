"""CLI wrapper for free point-in-time data importers (rules, BaoStock, AkShare)."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from agu.config import Settings
from agu.free_data_importers import (
    seed_price_limit_rules_and_classifications,
    sync_akshare_sectors,
    sync_baostock_adjustment_factors,
    sync_baostock_financials,
    sync_instrument_lifespans,
)
from agu.meta_store import default_meta_db_path, finish_sync_job, open_meta_db, record_sync_job
from agu.storage import open_database_with_retry


def _load_instruments_file(path_value: str) -> list[str]:
    path = Path(path_value).expanduser().resolve()
    if not path.is_file():
        raise SystemExit(f"--instruments-file not found: {path}")
    items: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            items.append(line.upper())
    return list(dict.fromkeys(items))


def main() -> int:
    parser = argparse.ArgumentParser(description="Import free reference, financial, & sector data.")
    parser.add_argument("--sync-lifespans", action="store_true")
    parser.add_argument("--seed-rules", action="store_true")
    parser.add_argument("--sync-financials", action="store_true")
    parser.add_argument("--sync-adjust-factors", action="store_true")
    parser.add_argument("--instruments", default=None)
    parser.add_argument("--instruments-file", default=None)
    parser.add_argument("--years", default="2024,2025,2026")
    parser.add_argument("--sync-sectors", action="store_true")
    parser.add_argument("--max-sectors", type=int, default=20)
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--no-sector-members", action="store_true")
    parser.add_argument("--batch-id-prefix", default=None)
    args = parser.parse_args()

    if not (
        args.sync_lifespans
        or args.seed_rules
        or args.sync_financials
        or args.sync_adjust_factors
        or args.sync_sectors
    ):
        raise SystemExit(
            "Select at least one: --sync-lifespans, --seed-rules, "
            "--sync-financials, --sync-adjust-factors, --sync-sectors"
        )

    settings = Settings.from_env()
    meta_conn = open_meta_db(default_meta_db_path(settings.data_dir))
    selected = [
        name
        for flag, name in (
            (args.sync_lifespans, "lifespans"),
            (args.seed_rules, "rules"),
            (args.sync_financials, "financials"),
            (args.sync_adjust_factors, "adjust_factors"),
            (args.sync_sectors, "sectors"),
        )
        if flag
    ]
    job = record_sync_job(
        meta_conn,
        job_type=f"sync_free_data:{','.join(selected)}",
        status="running",
    )
    connection = None
    output: dict[str, object] = {}
    try:
        try:
            connection = open_database_with_retry(settings, read_only=False)
            if args.sync_lifespans:
                output["instrument_lifespans"] = sync_instrument_lifespans(
                    connection,
                    settings,
                    batch_id_prefix=args.batch_id_prefix,
                )

            if args.seed_rules:
                output["rules_and_classifications"] = seed_price_limit_rules_and_classifications(
                    connection,
                    settings,
                    batch_id_prefix=args.batch_id_prefix,
                )

            if args.sync_financials:
                inst_ids: list[str] = []
                if args.instruments:
                    inst_ids.extend(
                        i.strip().upper() for i in args.instruments.split(",") if i.strip()
                    )
                if args.instruments_file:
                    inst_ids.extend(_load_instruments_file(args.instruments_file))
                inst_ids = list(dict.fromkeys(inst_ids))
                if not inst_ids:
                    raise SystemExit("Provide --instruments or --instruments-file for financials.")
                years = [int(y.strip()) for y in args.years.split(",") if y.strip()]
                output["baostock_financials"] = sync_baostock_financials(
                    connection,
                    settings,
                    inst_ids,
                    years=years,
                    batch_id_prefix=args.batch_id_prefix,
                )

            if args.sync_adjust_factors:
                inst_ids = []
                if args.instruments:
                    inst_ids.extend(
                        i.strip().upper() for i in args.instruments.split(",") if i.strip()
                    )
                if args.instruments_file:
                    inst_ids.extend(_load_instruments_file(args.instruments_file))
                inst_ids = list(dict.fromkeys(inst_ids))
                if not inst_ids:
                    raise SystemExit(
                        "Provide --instruments or --instruments-file for adjustment factors."
                    )
                end_d = date.fromisoformat(args.end_date) if args.end_date else date.today()
                start_d = (
                    date.fromisoformat(args.start_date)
                    if args.start_date
                    else end_d - timedelta(days=365 * 5)
                )
                output["baostock_adjust_factors"] = sync_baostock_adjustment_factors(
                    connection,
                    settings,
                    inst_ids,
                    start_date=start_d,
                    end_date=end_d,
                    batch_id_prefix=args.batch_id_prefix,
                )

            if args.sync_sectors:
                end_d = date.fromisoformat(args.end_date) if args.end_date else date.today()
                start_d = (
                    date.fromisoformat(args.start_date)
                    if args.start_date
                    else end_d - timedelta(days=90)
                )
                output["akshare_sectors"] = sync_akshare_sectors(
                    connection,
                    settings,
                    start_date=start_d,
                    end_date=end_d,
                    max_sectors=args.max_sectors,
                    include_members=not args.no_sector_members,
                    batch_id_prefix=args.batch_id_prefix,
                )
        except BaseException as exc:
            finish_sync_job(meta_conn, job.job_id, status="failed", error_message=str(exc))
            raise
        finish_sync_job(meta_conn, job.job_id, status="succeeded", summary=output)
    finally:
        if connection is not None:
            connection.close()
        meta_conn.close()

    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
