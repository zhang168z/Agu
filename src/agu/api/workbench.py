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
    list_sync_jobs,
    list_trade_playbooks,
    list_watchlist_items,
    open_meta_db,
    record_sync_job,
    update_trade_playbook_status,
    upsert_watchlist_item,
)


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

    return router
