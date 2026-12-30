"""Sync concept boards, Tencent market-cap snapshots, and AKShare limit pools."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from agu.config import Settings
from agu.free_data_importers import sync_akshare_sectors
from agu.review_data import (
    backfill_bar_versions,
    backfill_missing_list_dates,
    sync_limit_pools,
    sync_market_cap_snapshot,
    sync_sina_concepts,
    sync_sina_trade_calendar,
    sync_tencent_daily_bars,
    sync_tencent_daily_snapshot_bars,
    sync_tencent_index_bars,
)
from agu.storage import initialize_schema

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Sync data required for the beginner review tool.")
    parser.add_argument("--trade-date", default=None, help="ISO YYYY-MM-DD (default: today CST)")
    parser.add_argument("--backfill", action="store_true", help="Pull 1 year of concept history.")
    parser.add_argument("--days", type=int, default=None, help="Override lookback calendar days.")
    parser.add_argument("--force", action="store_true", help="Ignore daily_bar checkpoints.")
    parser.add_argument("--max-concepts", type=int, default=0, help="0 = all concept boards.")
    parser.add_argument("--interval", type=float, default=1.5, help="Seconds between EM requests.")
    parser.add_argument("--skip-concepts", action="store_true")
    parser.add_argument("--skip-snapshots", action="store_true")
    parser.add_argument("--skip-pools", action="store_true")
    parser.add_argument("--sync-tencent-bars", action="store_true")
    parser.add_argument("--fast-snapshot", action="store_true")
    parser.add_argument("--sync-calendar", action="store_true")
    parser.add_argument("--backfill-versions", action="store_true")
    parser.add_argument("--fix-list-dates", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    from datetime import datetime

    target = (
        date.fromisoformat(args.trade_date)
        if args.trade_date
        else datetime.now(_SHANGHAI_TZ).date()
    )
    lookback_days = args.days if args.days is not None else (370 if args.backfill else 15)
    start_date = target - timedelta(days=lookback_days)

    from agu.storage import open_database_with_retry

    settings = Settings.from_env()
    conn = open_database_with_retry(settings)
    try:
        initialize_schema(conn)
        output: dict[str, object] = {"trade_date": target.isoformat(), "backfill": args.backfill}

        if args.sync_calendar:
            output["trade_calendar"] = sync_sina_trade_calendar(conn)

        if args.sync_tencent_bars:
            output["tencent_index_bars"] = sync_tencent_index_bars(conn, start_date, target)
            output["tencent_daily_bars"] = sync_tencent_daily_bars(
                conn, start_date, target, max_workers=args.workers, force=args.force
            )
            output["bar_versions"] = backfill_bar_versions(conn)
        elif args.fast_snapshot:
            output["fast_snapshot"] = sync_tencent_daily_snapshot_bars(conn, trade_date=None)
        elif args.backfill_versions:
            output["bar_versions"] = backfill_bar_versions(conn)

        if args.fix_list_dates:
            output["list_dates_backfilled"] = backfill_missing_list_dates(conn)

        if not args.skip_snapshots:
            output["market_cap_snapshot"] = sync_market_cap_snapshot(conn, target)

        if not args.skip_pools:
            output["limit_pools"] = sync_limit_pools(conn, target)

        if not args.skip_concepts:
            output["concepts"] = sync_sina_concepts(conn)
            if args.max_concepts > 0:
                output["em_concepts"] = sync_akshare_sectors(
                    conn,
                    settings,
                    start_date=start_date,
                    end_date=target,
                    max_sectors=args.max_concepts,
                    include_members=True,
                    board_kind="concept",
                    request_interval_seconds=args.interval,
                )

        print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
