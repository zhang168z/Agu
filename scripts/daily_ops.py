"""CLI entrypoint for generating Agu daily research reports."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime

from agu.config import Settings
from agu.daily_ops import generate_daily_ops_report
from agu.meta_store import default_meta_db_path, finish_sync_job, open_meta_db, record_sync_job


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Agu daily operations research report.")
    parser.add_argument(
        "--trade-date",
        default=date.today().isoformat(),
        help="Target trade date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--asof",
        default=datetime.now(UTC).isoformat(),
        help="Timezone-aware ISO as-of timestamp.",
    )
    parser.add_argument("--top-n", type=int, default=3, help="Top N stocks for agent summaries.")
    parser.add_argument("--benchmark", default="000300.SH", help="Benchmark index ID.")
    args = parser.parse_args()

    settings = Settings.from_env()
    meta_conn = open_meta_db(default_meta_db_path(settings.data_dir))
    job = record_sync_job(meta_conn, job_type="daily_ops_report", status="running")
    try:
        summary = generate_daily_ops_report(
            settings,
            trade_date=date.fromisoformat(args.trade_date),
            asof=datetime.fromisoformat(args.asof),
            top_n=args.top_n,
            benchmark_index_id=args.benchmark or None,
        )
        payload = {
            "trade_date": summary.trade_date.isoformat(),
            "markdown_path": summary.markdown_path,
            "json_path": summary.json_path,
            "scanned_count": summary.scanned_count,
            "top_instruments": list(summary.top_instruments),
            "free_disk_gb": summary.free_disk_gb,
        }
        finish_sync_job(meta_conn, job.job_id, status="succeeded", summary=payload)
    except BaseException as exc:
        finish_sync_job(meta_conn, job.job_id, status="failed", error_message=str(exc))
        raise
    finally:
        meta_conn.close()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
