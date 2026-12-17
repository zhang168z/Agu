"""Durable provider cursors for safe incremental collection."""

from __future__ import annotations

from datetime import UTC, datetime

import duckdb


def get_checkpoint(
    connection: duckdb.DuckDBPyConnection,
    provider_id: str,
    dataset: str,
    scope_key: str = "*",
) -> str | None:
    row = connection.execute(
        """SELECT cursor_value FROM provider_checkpoints
           WHERE provider_id=? AND dataset=? AND scope_key=?""",
        [provider_id, dataset, scope_key],
    ).fetchone()
    return None if row is None else row[0]


def save_checkpoint(
    connection: duckdb.DuckDBPyConnection,
    provider_id: str,
    dataset: str,
    cursor_value: str | None,
    scope_key: str = "*",
) -> None:
    if not provider_id.strip() or not dataset.strip() or not scope_key.strip():
        raise ValueError("provider_id, dataset, and scope_key cannot be empty")
    connection.execute(
        """INSERT INTO provider_checkpoints
           (provider_id,dataset,scope_key,cursor_value,last_success_at,updated_at)
           VALUES (?,?,?,?,?,?)
           ON CONFLICT(provider_id,dataset,scope_key) DO UPDATE SET
             cursor_value=excluded.cursor_value,
             last_success_at=excluded.last_success_at,
             updated_at=excluded.updated_at""",
        [provider_id, dataset, scope_key, cursor_value,
         datetime.now(UTC).replace(tzinfo=None), datetime.now(UTC).replace(tzinfo=None)],
    )
