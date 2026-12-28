"""Workbench API router backed by SQLite WAL metadata store (ADR-002)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from agu.config import Settings
from agu.meta_store import (
    create_trade_playbook,
    default_meta_db_path,
    delete_watchlist_item,
    get_meta_db_health,
    list_paper_trade_tags,
    list_sync_jobs,
    list_trade_playbooks,
    list_watchlist_items,
    open_meta_db,
    record_sync_job,
    update_trade_playbook_status,
    upsert_paper_trade_tag,
    upsert_watchlist_item,
)
from agu.storage import open_database


class WatchlistUpsertPayload(BaseModel):
    tier: str
    instrument_id: str
    notes: str | None = None


class PlaybookCreatePayload(BaseModel):
    trade_date: str
    instrument_id: str
    thesis: str
    entry_trigger: str | None = None
    stop_loss: str | None = None
    target_price: str | None = None
    invalidation_rule: str | None = None


class PlaybookStatusPayload(BaseModel):
    status: str


class SyncJobTriggerPayload(BaseModel):
    job_type: str = "incremental_check"
    notes: str | None = None


class OrderTagPayload(BaseModel):
    strategy_tag: str | None = None
    discipline_tag: str | None = None
    emotion_tag: str | None = None
    notes: str | None = None


def build_workbench_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/workbench", tags=["workbench"])
    db_path = default_meta_db_path(settings.data_dir)

    @router.get("/health")
    def workbench_health() -> dict[str, Any]:
        meta = get_meta_db_health(db_path)
        duckdb_path = settings.data_dir / "agu.duckdb"
        return {
            "meta_sqlite": meta,
            "duckdb_exists": duckdb_path.is_file(),
            "duckdb_path": str(duckdb_path),
        }

    @router.get("/watchlists")
    def get_watchlists(tier: str | None = Query(default=None)) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            try:
                items = list_watchlist_items(conn, tier=tier)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {
                "count": len(items),
                "items": [
                    {
                        "item_id": i.item_id,
                        "tier": i.tier,
                        "instrument_id": i.instrument_id,
                        "notes": i.notes,
                        "added_at": i.added_at,
                        "updated_at": i.updated_at,
                    }
                    for i in items
                ],
            }
        finally:
            conn.close()

    @router.post("/watchlists")
    def add_watchlist_item(payload: WatchlistUpsertPayload) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            try:
                item = upsert_watchlist_item(
                    conn,
                    tier=payload.tier,
                    instrument_id=payload.instrument_id,
                    notes=payload.notes,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {
                "item_id": item.item_id,
                "tier": item.tier,
                "instrument_id": item.instrument_id,
                "notes": item.notes,
                "added_at": item.added_at,
                "updated_at": item.updated_at,
            }
        finally:
            conn.close()

    @router.delete("/watchlists/{tier}/{instrument_id}")
    def remove_watchlist_item(tier: str, instrument_id: str) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            deleted = delete_watchlist_item(conn, tier=tier, instrument_id=instrument_id)
            return {
                "deleted": deleted,
                "tier": tier.lower(),
                "instrument_id": instrument_id.upper(),
            }
        finally:
            conn.close()

    @router.get("/playbooks")
    def get_playbooks(
        limit: int = Query(default=50, ge=1, le=200),
        instrument_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            items = list_trade_playbooks(conn, limit=limit, instrument_id=instrument_id)
            return {
                "count": len(items),
                "items": [
                    {
                        "playbook_id": p.playbook_id,
                        "trade_date": p.trade_date,
                        "instrument_id": p.instrument_id,
                        "thesis": p.thesis,
                        "entry_trigger": p.entry_trigger,
                        "stop_loss": p.stop_loss,
                        "target_price": p.target_price,
                        "invalidation_rule": p.invalidation_rule,
                        "status": p.status,
                        "created_at": p.created_at,
                        "updated_at": p.updated_at,
                    }
                    for p in items
                ],
            }
        finally:
            conn.close()

    @router.post("/playbooks")
    def add_playbook(payload: PlaybookCreatePayload) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            try:
                p = create_trade_playbook(
                    conn,
                    trade_date=payload.trade_date,
                    instrument_id=payload.instrument_id,
                    thesis=payload.thesis,
                    entry_trigger=payload.entry_trigger,
                    stop_loss=payload.stop_loss,
                    target_price=payload.target_price,
                    invalidation_rule=payload.invalidation_rule,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {
                "playbook_id": p.playbook_id,
                "trade_date": p.trade_date,
                "instrument_id": p.instrument_id,
                "thesis": p.thesis,
                "entry_trigger": p.entry_trigger,
                "stop_loss": p.stop_loss,
                "target_price": p.target_price,
                "invalidation_rule": p.invalidation_rule,
                "status": p.status,
                "created_at": p.created_at,
                "updated_at": p.updated_at,
            }
        finally:
            conn.close()

    @router.patch("/playbooks/{playbook_id}")
    def patch_playbook(playbook_id: str, payload: PlaybookStatusPayload) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            try:
                p = update_trade_playbook_status(
                    conn, playbook_id=playbook_id, status=payload.status
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {
                "playbook_id": p.playbook_id,
                "status": p.status,
                "updated_at": p.updated_at,
            }
        finally:
            conn.close()

    @router.get("/sync/jobs")
    def get_sync_jobs(limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            items = list_sync_jobs(conn, limit=limit)
            return {
                "count": len(items),
                "items": [
                    {
                        "job_id": j.job_id,
                        "job_type": j.job_type,
                        "status": j.status,
                        "started_at": j.started_at,
                        "finished_at": j.finished_at,
                        "summary": j.summary,
                        "error_message": j.error_message,
                    }
                    for j in items
                ],
            }
        finally:
            conn.close()

    @router.post("/sync/trigger")
    def trigger_sync_job(payload: SyncJobTriggerPayload) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            job = record_sync_job(
                conn,
                job_type=payload.job_type,
                status="queued",
                summary={"notes": payload.notes} if payload.notes else None,
            )
            return {
                "job_id": job.job_id,
                "job_type": job.job_type,
                "status": job.status,
                "started_at": job.started_at,
                "summary": job.summary,
            }
        finally:
            conn.close()

    @router.put("/journal/orders/{order_id}/tags")
    def tag_order(order_id: str, payload: OrderTagPayload) -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            try:
                return upsert_paper_trade_tag(
                    conn,
                    order_id=order_id,
                    strategy_tag=payload.strategy_tag,
                    discipline_tag=payload.discipline_tag,
                    emotion_tag=payload.emotion_tag,
                    notes=payload.notes,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            conn.close()

    @router.get("/journal/orders/tags")
    def get_order_tags() -> dict[str, Any]:
        conn = open_meta_db(db_path)
        try:
            tags = list_paper_trade_tags(conn)
            return {"count": len(tags), "items": tags}
        finally:
            conn.close()

    @router.get("/journal/attribution")
    def journal_attribution() -> dict[str, Any]:
        meta = open_meta_db(db_path)
        try:
            tags_by_order = list_paper_trade_tags(meta)
        finally:
            meta.close()

        duckdb_path = settings.data_dir / "agu.duckdb"
        if not duckdb_path.is_file():
            return {"by_strategy": [], "by_discipline": [], "closed_trades": 0}

        duck = open_database(settings, read_only=True)
        try:
            has_orders = int(
                duck.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.tables
                    WHERE table_schema = 'main' AND table_name = 'paper_orders'
                    """
                ).fetchone()[0]
            )
            if not has_orders:
                return {"by_strategy": [], "by_discipline": [], "closed_trades": 0}
            rows = duck.execute(
                """
                SELECT order_id, realized_pnl, strategy_ref
                FROM paper_orders
                WHERE status = 'filled' AND side = 'sell' AND realized_pnl IS NOT NULL
                """
            ).fetchall()
        finally:
            duck.close()

        def _summarize(key_fn) -> list[dict[str, Any]]:
            buckets: dict[str, list[float]] = {}
            for oid, pnl_raw, strat_ref in rows:
                tag = tags_by_order.get(str(oid), {})
                label = key_fn(tag, strat_ref) or "untagged"
                buckets.setdefault(label, []).append(float(pnl_raw))
            output: list[dict[str, Any]] = []
            for label, pnls in sorted(buckets.items()):
                wins = [p for p in pnls if p > 0]
                losses = [p for p in pnls if p < 0]
                gross_win = sum(wins)
                gross_loss = abs(sum(losses))
                output.append(
                    {
                        "label": label,
                        "trades": len(pnls),
                        "wins": len(wins),
                        "losses": len(losses),
                        "win_rate_pct": round(len(wins) / len(pnls) * 100.0, 2),
                        "total_pnl": round(sum(pnls), 2),
                        "profit_factor": (
                            round(gross_win / gross_loss, 2) if gross_loss > 0 else None
                        ),
                    }
                )
            return output

        return {
            "closed_trades": len(rows),
            "by_strategy": _summarize(lambda t, s: t.get("strategy_tag") or s),
            "by_discipline": _summarize(lambda t, _s: t.get("discipline_tag")),
        }

    return router
