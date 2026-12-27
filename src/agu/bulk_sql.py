"""Fast set-based DuckDB bulk insert helper using temporary CSV staging."""

from __future__ import annotations

import csv
import re
import tempfile
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

import duckdb

_NULL_SENTINEL = "__AGU_NULL__"
_VALUES_RE = re.compile(r"VALUES\s*\(\s*\?(?:\s*,\s*\?)*\s*\)", re.IGNORECASE)


def _format_cell(value: object) -> str:
    if value is None:
        return _NULL_SENTINEL
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, date | datetime):
        return value.isoformat()
    return str(value)


def _staging_parent(connection: duckdb.DuckDBPyConnection) -> Path | None:
    for _seq, name, file_path in connection.execute("PRAGMA database_list").fetchall():
        if name == "main" and file_path:
            target = Path(str(file_path)).parent / "tmp"
            target.mkdir(parents=True, exist_ok=True)
            return target
    return None


def execute_bulk_values(
    connection: duckdb.DuckDBPyConnection,
    sql: str,
    column_types: Sequence[str],
    rows: Sequence[Sequence[object]],
) -> None:
    """Execute an ``INSERT ... VALUES (?, ...) ...`` statement as one set-based load.

    DuckDB 1.5's row-by-row ``executemany`` with ``ON CONFLICT`` degrades severely on
    multi-thousand-row batches. Staging into a temporary UTF-8 CSV inside the database's
    data directory ``tmp/`` and loading via ``read_csv`` preserves exact SQL semantics
    and transaction atomicity while running orders of magnitude faster.
    """
    if not rows:
        return
    if not column_types:
        raise ValueError("column_types cannot be empty")
    expected_width = len(column_types)
    for row in rows:
        if len(row) != expected_width:
            raise ValueError(
                f"row width {len(row)} does not match column_types length {expected_width}"
            )

    projections = ", ".join(
        f"CAST(column{idx} AS {col_type})" for idx, col_type in enumerate(column_types)
    )
    columns_spec = ", ".join(f"'column{idx}': 'VARCHAR'" for idx in range(expected_width))
    select_clause = (
        f"SELECT {projections} FROM read_csv(?, header=false, "
        f"columns={{{columns_spec}}}, quote='\"', escape='\"', "
        f"nullstr='{_NULL_SENTINEL}')"
    )
    rewritten, count = _VALUES_RE.subn(lambda _match: select_clause, sql, count=1)
    if count != 1:
        raise ValueError("sql must contain exactly one VALUES (?, ...) placeholder clause")

    base_dir = _staging_parent(connection)
    with tempfile.TemporaryDirectory(dir=base_dir) as temp_dir:
        csv_file = Path(temp_dir) / "batch.csv"
        with csv_file.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, quoting=csv.QUOTE_MINIMAL)
            for row in rows:
                writer.writerow([_format_cell(value) for value in row])
        connection.execute(rewritten, [str(csv_file)])
