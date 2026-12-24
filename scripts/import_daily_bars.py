from __future__ import annotations

import argparse
import json
from pathlib import Path

from agu.config import Settings
from agu.ingestion import ingest_daily_bars_file
from agu.storage import open_database


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stream a normalized CSV/Parquet daily-bar file into Agu DuckDB."
    )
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

    connection = open_database(settings)
    try:
        result = ingest_daily_bars_file(
            connection,
            args.file,
            source=args.source,
            batch_id=args.batch_id,
            batch_size=args.batch_size,
            temp_directory=settings.data_dir / "tmp" / "file-import",
        )
    finally:
        connection.close()

    print(
        json.dumps(
            {
                "database_path": str(database_path),
                "file_path": str(args.file.expanduser().resolve()),
                "source": args.source,
                "batch_id": result.batch_id,
                "rows_processed": result.rows_processed,
                "batch_size": result.batch_size,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
