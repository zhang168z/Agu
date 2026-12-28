"""SQLite (WAL mode) metadata store for mutable workbench operational state.

Implements ADR-002 read/write separation:
- Analytical market history (daily_bars, financial_report_versions, sectors, etc.)
  stays in DuckDB + Parquet.
- Mutable operational state (tiered watchlists, pre-market trade playbooks,
  paper-trade review tags, and sync job logs) lives in SQLite WAL so UI writes
  never contend with DuckDB analytical read locks.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

WATCHLIST_TIERS = frozenset({"leader", "pullback", "holding", "blacklist"})
PLAYBOOK_STATUSES = frozenset({"planned", "triggered", "executed", "cancelled"})


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def default_meta_db_path(data_dir: Path) -> Path:
    return (data_dir / "agu_meta.sqlite3").expanduser().resolve()


def open_meta_db(db_path: Path) -> sqlite3.Connection:
    """Open SQLite metadata database in WAL mode and ensure schema exists."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS watchlist_items (
            item_id TEXT PRIMARY KEY,
            tier TEXT NOT NULL,
            instrument_id TEXT NOT NULL,
            notes TEXT,
            added_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tier, instrument_id)
        );

        CREATE TABLE IF NOT EXISTS trade_playbooks (
            playbook_id TEXT PRIMARY KEY,
            trade_date TEXT NOT NULL,
            instrument_id TEXT NOT NULL,
            thesis TEXT NOT NULL,
            entry_trigger TEXT,
            stop_loss TEXT,
            target_price TEXT,
            invalidation_rule TEXT,
            status TEXT NOT NULL DEFAULT 'planned',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sync_job_logs (
            job_id TEXT PRIMARY KEY,
            job_type TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            summary_json TEXT,
            error_message TEXT
        );

        CREATE TABLE IF NOT EXISTS paper_trade_tags (
            order_id TEXT PRIMARY KEY,
            strategy_tag TEXT,
            discipline_tag TEXT,
            emotion_tag TEXT,
            notes TEXT,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    return conn


@dataclass(frozen=True, slots=True)
class WatchlistItem:
    item_id: str
    tier: str
    instrument_id: str
    notes: str | None
    added_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class TradePlaybook:
    playbook_id: str
    trade_date: str
    instrument_id: str
    thesis: str
    entry_trigger: str | None
    stop_loss: str | None
    target_price: str | None
    invalidation_rule: str | None
    status: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class SyncJobLog:
    job_id: str
    job_type: str
    status: str
    started_at: str
    finished_at: str | None
    summary: dict[str, Any] | None
    error_message: str | None


def upsert_watchlist_item(
    conn: sqlite3.Connection,
    *,
    tier: str,
    instrument_id: str,
    notes: str | None = None,
) -> WatchlistItem:
    clean_tier = tier.strip().lower()
    if clean_tier not in WATCHLIST_TIERS:
        allowed = ", ".join(sorted(WATCHLIST_TIERS))
        raise ValueError(f"tier must be one of: {allowed}")
    clean_inst = instrument_id.strip().upper()
    if not clean_inst:
        raise ValueError("instrument_id cannot be empty")
    now = _utc_now_iso()
    clean_notes = notes.strip() if notes and notes.strip() else None
    item_id = uuid.uuid4().hex[:12]
    conn.execute(
        """
        INSERT INTO watchlist_items (item_id, tier, instrument_id, notes, added_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (tier, instrument_id) DO UPDATE SET
            notes = excluded.notes,
            updated_at = excluded.updated_at
        """,
        (item_id, clean_tier, clean_inst, clean_notes, now, now),
    )
    conn.commit()
    row = conn.execute(
        """
        SELECT item_id, tier, instrument_id, notes, added_at, updated_at
        FROM watchlist_items WHERE tier = ? AND instrument_id = ?
        """,
        (clean_tier, clean_inst),
    ).fetchone()
    return WatchlistItem(
        item_id=str(row["item_id"]),
        tier=str(row["tier"]),
        instrument_id=str(row["instrument_id"]),
        notes=row["notes"],
        added_at=str(row["added_at"]),
        updated_at=str(row["updated_at"]),
    )


def list_watchlist_items(
    conn: sqlite3.Connection,
    *,
    tier: str | None = None,
) -> list[WatchlistItem]:
    if tier is not None:
        clean_tier = tier.strip().lower()
        if clean_tier not in WATCHLIST_TIERS:
            raise ValueError(f"Unknown watchlist tier: {tier}")
        rows = conn.execute(
            """
            SELECT item_id, tier, instrument_id, notes, added_at, updated_at
            FROM watchlist_items WHERE tier = ?
            ORDER BY updated_at DESC, instrument_id ASC
            """,
            (clean_tier,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT item_id, tier, instrument_id, notes, added_at, updated_at
            FROM watchlist_items
            ORDER BY tier ASC, updated_at DESC, instrument_id ASC
            """
        ).fetchall()
    return [
        WatchlistItem(
            item_id=str(r["item_id"]),
            tier=str(r["tier"]),
            instrument_id=str(r["instrument_id"]),
            notes=r["notes"],
            added_at=str(r["added_at"]),
            updated_at=str(r["updated_at"]),
        )
        for r in rows
    ]


def delete_watchlist_item(
    conn: sqlite3.Connection,
    *,
    tier: str,
    instrument_id: str,
) -> bool:
    cur = conn.execute(
        "DELETE FROM watchlist_items WHERE tier = ? AND instrument_id = ?",
        (tier.strip().lower(), instrument_id.strip().upper()),
    )
    conn.commit()
    return cur.rowcount > 0


def create_trade_playbook(
    conn: sqlite3.Connection,
    *,
    trade_date: str,
    instrument_id: str,
    thesis: str,
    entry_trigger: str | None = None,
    stop_loss: str | None = None,
    target_price: str | None = None,
    invalidation_rule: str | None = None,
) -> TradePlaybook:
    clean_inst = instrument_id.strip().upper()
    clean_thesis = thesis.strip()
    if not clean_inst:
        raise ValueError("instrument_id cannot be empty")
    if not clean_thesis:
        raise ValueError("thesis cannot be empty")
    now = _utc_now_iso()
    playbook_id = uuid.uuid4().hex[:12]
    conn.execute(
        """
        INSERT INTO trade_playbooks (
            playbook_id, trade_date, instrument_id, thesis,
            entry_trigger, stop_loss, target_price, invalidation_rule,
            status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
        """,
        (
            playbook_id,
            trade_date.strip(),
            clean_inst,
            clean_thesis,
            entry_trigger.strip() if entry_trigger and entry_trigger.strip() else None,
            stop_loss.strip() if stop_loss and stop_loss.strip() else None,
            target_price.strip() if target_price and target_price.strip() else None,
            invalidation_rule.strip() if invalidation_rule and invalidation_rule.strip() else None,
            now,
            now,
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM trade_playbooks WHERE playbook_id = ?", (playbook_id,)
    ).fetchone()
    return _row_to_playbook(row)


def _row_to_playbook(row: sqlite3.Row) -> TradePlaybook:
    return TradePlaybook(
        playbook_id=str(row["playbook_id"]),
        trade_date=str(row["trade_date"]),
        instrument_id=str(row["instrument_id"]),
        thesis=str(row["thesis"]),
        entry_trigger=row["entry_trigger"],
        stop_loss=row["stop_loss"],
        target_price=row["target_price"],
        invalidation_rule=row["invalidation_rule"],
        status=str(row["status"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def list_trade_playbooks(
    conn: sqlite3.Connection,
    *,
    limit: int = 50,
    instrument_id: str | None = None,
) -> list[TradePlaybook]:
    if instrument_id:
        rows = conn.execute(
            """
            SELECT * FROM trade_playbooks WHERE instrument_id = ?
            ORDER BY trade_date DESC, created_at DESC LIMIT ?
            """,
            (instrument_id.strip().upper(), limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM trade_playbooks
            ORDER BY trade_date DESC, created_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [_row_to_playbook(r) for r in rows]


def update_trade_playbook_status(
    conn: sqlite3.Connection,
    *,
    playbook_id: str,
    status: str,
) -> TradePlaybook:
    clean_status = status.strip().lower()
    if clean_status not in PLAYBOOK_STATUSES:
        allowed = ", ".join(sorted(PLAYBOOK_STATUSES))
        raise ValueError(f"status must be one of: {allowed}")
    now = _utc_now_iso()
    cur = conn.execute(
        "UPDATE trade_playbooks SET status = ?, updated_at = ? WHERE playbook_id = ?",
        (clean_status, now, playbook_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        raise LookupError(f"playbook not found: {playbook_id}")
    row = conn.execute(
        "SELECT * FROM trade_playbooks WHERE playbook_id = ?", (playbook_id,)
    ).fetchone()
    return _row_to_playbook(row)


def record_sync_job(
    conn: sqlite3.Connection,
    *,
    job_type: str,
    status: str,
    summary: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> SyncJobLog:
    now = _utc_now_iso()
    job_id = uuid.uuid4().hex[:12]
    summary_json = json.dumps(summary, ensure_ascii=False) if summary is not None else None
    finished_at = now if status in {"succeeded", "failed"} else None
    conn.execute(
        """
        INSERT INTO sync_job_logs (
            job_id, job_type, status, started_at, finished_at, summary_json, error_message
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (job_id, job_type.strip(), status.strip(), now, finished_at, summary_json, error_message),
    )
    conn.commit()
    return SyncJobLog(
        job_id=job_id,
        job_type=job_type.strip(),
        status=status.strip(),
        started_at=now,
        finished_at=finished_at,
        summary=summary,
        error_message=error_message,
    )


def finish_sync_job(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    status: str,
    summary: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> None:
    now = _utc_now_iso()
    summary_json = json.dumps(summary, ensure_ascii=False) if summary is not None else None
    conn.execute(
        """
        UPDATE sync_job_logs
        SET status = ?, finished_at = ?, summary_json = ?, error_message = ?
        WHERE job_id = ?
        """,
        (status.strip(), now, summary_json, error_message, job_id),
    )
    conn.commit()


def list_sync_jobs(conn: sqlite3.Connection, *, limit: int = 30) -> list[SyncJobLog]:
    rows = conn.execute(
        "SELECT * FROM sync_job_logs ORDER BY started_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [
        SyncJobLog(
            job_id=str(r["job_id"]),
            job_type=str(r["job_type"]),
            status=str(r["status"]),
            started_at=str(r["started_at"]),
            finished_at=r["finished_at"],
            summary=json.loads(r["summary_json"]) if r["summary_json"] else None,
            error_message=r["error_message"],
        )
        for r in rows
    ]


def upsert_paper_trade_tag(
    conn: sqlite3.Connection,
    *,
    order_id: str,
    strategy_tag: str | None = None,
    discipline_tag: str | None = None,
    emotion_tag: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    clean_id = order_id.strip()
    if not clean_id:
        raise ValueError("order_id cannot be empty")
    now = _utc_now_iso()
    conn.execute(
        """
        INSERT INTO paper_trade_tags (
            order_id, strategy_tag, discipline_tag, emotion_tag, notes, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (order_id) DO UPDATE SET
            strategy_tag = excluded.strategy_tag,
            discipline_tag = excluded.discipline_tag,
            emotion_tag = excluded.emotion_tag,
            notes = excluded.notes,
            updated_at = excluded.updated_at
        """,
        (
            clean_id,
            strategy_tag.strip() if strategy_tag and strategy_tag.strip() else None,
            discipline_tag.strip() if discipline_tag and discipline_tag.strip() else None,
            emotion_tag.strip() if emotion_tag and emotion_tag.strip() else None,
            notes.strip() if notes and notes.strip() else None,
            now,
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM paper_trade_tags WHERE order_id = ?", (clean_id,)
    ).fetchone()
    return dict(row)


def list_paper_trade_tags(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute("SELECT * FROM paper_trade_tags").fetchall()
    return {str(r["order_id"]): dict(r) for r in rows}


def migrate_duckdb_paper_state_to_sqlite(
    duckdb_conn: duckdb.DuckDBPyConnection,
    sqlite_path: Path,
) -> dict[str, int]:
    """Safely mirror historical paper_orders strategy_ref metadata into SQLite tags."""
    has_orders = int(
        duckdb_conn.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = 'main' AND table_name = 'paper_orders'
            """
        ).fetchone()[0]
    )
    migrated = 0
    if has_orders:
        meta = open_meta_db(sqlite_path)
        try:
            rows = duckdb_conn.execute(
                """
                SELECT order_id, strategy_ref, notes
                FROM paper_orders
                WHERE strategy_ref IS NOT NULL OR notes IS NOT NULL
                """
            ).fetchall()
            for order_id, strategy_ref, notes in rows:
                exists = meta.execute(
                    "SELECT 1 FROM paper_trade_tags WHERE order_id = ?",
                    (str(order_id),),
                ).fetchone()
                if exists is None:
                    upsert_paper_trade_tag(
                        meta,
                        order_id=str(order_id),
                        strategy_tag=None if strategy_ref is None else str(strategy_ref),
                        notes=None if notes is None else str(notes),
                    )
                    migrated += 1
        finally:
            meta.close()
    return {"migrated_order_tags": migrated}


def get_meta_db_health(db_path: Path) -> dict[str, Any]:
    """Return SQLite WAL status and table row counts."""
    conn = open_meta_db(db_path)
    try:
        journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
        counts = {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in (
                "watchlist_items",
                "trade_playbooks",
                "sync_job_logs",
                "paper_trade_tags",
            )
        }
        return {
            "path": str(db_path),
            "journal_mode": journal_mode,
            "row_counts": counts,
        }
    finally:
        conn.close()
