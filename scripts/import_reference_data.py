from __future__ import annotations  # noqa: I001

import argparse
import json
import shutil
from pathlib import Path

from agu.config import Settings
from agu.reference_data import import_reference_data_file
from agu.storage import open_database_with_retry


DATASETS = (
    "instrument_master",
    "trade_calendar",
    "adjustment_factors",
    "instrument_classifications",
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stream normalized reference data CSV/Parquet files into Agu DuckDB."
    )
    parser.add_argument("--dataset", required=True, choices=DATASETS)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--batch-size", type=int, default=5_000)
    args = parser.parse_args()

    settings = Settings.from_env()
    database_path = settings.data_dir / "agu.duckdb"
    if not database_path.is_file():
        raise SystemExit(
            f"Database does not exist: {database_path}. "
            "Run scripts/Initialize-Storage.ps1 first."
        )
    input_path = args.file.expanduser().resolve()
    if not input_path.is_file():
        raise SystemExit(f"Input file does not exist: {input_path}")
    multiplier = 4 if input_path.suffix.lower() in {".parquet", ".pq"} else 3
    estimated_growth = max(input_path.stat().st_size * multiplier, 512 * 1024**2)
    required_free = settings.min_free_disk_gb * 1024**3 + estimated_growth
    free_bytes = shutil.disk_usage(settings.data_dir).free
    if free_bytes < required_free:
        raise SystemExit(
            "Insufficient disk reserve for import: "
            f"free={free_bytes} bytes, estimated_required={required_free} bytes "
            f"(reserve={settings.min_free_disk_gb} GB plus "
            f"{multiplier}x input-size estimate)."
        )

    connection = open_database_with_retry(settings)
    try:
        result = import_reference_data_file(
            connection,
            input_path,
            dataset=args.dataset,
            source=args.source,
            batch_id=args.batch_id,
            batch_size=args.batch_size,
            temp_directory=settings.data_dir / "tmp" / "reference-file-import",
        )
    finally:
        connection.close()

    print(
        json.dumps(
            {
                "database_path": str(database_path),
                "file_path": str(input_path),
                "dataset": result.dataset,
                "source": args.source,
                "batch_id": result.batch_id,
                "rows_processed": result.rows_processed,
                "batch_size": args.batch_size,
                "input_bytes": input_path.stat().st_size,
                "estimated_growth_bytes": estimated_growth,
                "required_free_bytes": required_free,
                "free_bytes_before_import": free_bytes,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
