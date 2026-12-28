from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.meta_store import (
    default_meta_db_path,
    get_meta_db_health,
    migrate_duckdb_paper_state_to_sqlite,
    open_meta_db,
    upsert_paper_trade_tag,
)
from agu.paper_trading import create_paper_account, submit_paper_order
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_sqlite_wal_meta_store_and_workbench_api(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db_path = default_meta_db_path(settings.data_dir)
    health = get_meta_db_health(db_path)
    assert health["journal_mode"].lower() == "wal"

    client = TestClient(create_app(settings))

    # Tiered watchlist CRUD
    w_add = client.post(
        "/api/v1/workbench/watchlists",
        json={"tier": "leader", "instrument_id": "600519.SH", "notes": "核心主线"},
    )
    assert w_add.status_code == 200
    assert w_add.json()["tier"] == "leader"
    assert w_add.json()["instrument_id"] == "600519.SH"

    w_bad = client.post(
        "/api/v1/workbench/watchlists",
        json={"tier": "invalid_tier", "instrument_id": "600519.SH"},
    )
    assert w_bad.status_code == 422

    w_list = client.get("/api/v1/workbench/watchlists", params={"tier": "leader"})
    assert w_list.status_code == 200
    assert w_list.json()["count"] == 1

    # If-Then playbook CRUD
    pb = client.post(
        "/api/v1/workbench/playbooks",
        json={
            "trade_date": "2026-12-28",
            "instrument_id": "600519.SH",
            "thesis": "回踩20日线缩量企稳",
            "entry_trigger": "站稳1500元且成交额放大",
            "stop_loss": "1440",
            "target_price": "1620",
        },
    )
    assert pb.status_code == 200
    pb_id = pb.json()["playbook_id"]
    pb_patch = client.patch(
        f"/api/v1/workbench/playbooks/{pb_id}",
        json={"status": "triggered"},
    )
    assert pb_patch.status_code == 200
    assert pb_patch.json()["status"] == "triggered"

    # Sync ops job queue log
    job = client.post(
        "/api/v1/workbench/sync/trigger",
        json={"job_type": "incremental_daily_bars", "notes": "manual test"},
    )
    assert job.status_code == 200
    assert job.json()["status"] == "queued"

    jobs = client.get("/api/v1/workbench/sync/jobs")
    assert jobs.status_code == 200
    assert jobs.json()["count"] == 1

    # Delete watchlist item
    w_del = client.delete("/api/v1/workbench/watchlists/leader/600519.SH")
    assert w_del.status_code == 200
    assert w_del.json()["deleted"] is True


def test_duckdb_paper_state_migration_to_sqlite(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    duck = initialize_database(settings)
    meta_path = default_meta_db_path(settings.data_dir)
    try:
        acc = create_paper_account(duck, name="MigAcc", initial_cash=Decimal("200000"))
        order = submit_paper_order(
            duck,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 22),
            instrument_id="600519.SH",
            side="buy",
            quantity=100,
            price=Decimal("100"),
            strategy_ref="momentum_pullback",
            notes="follow plan",
        )
        res = migrate_duckdb_paper_state_to_sqlite(duck, meta_path)
        assert res["migrated_order_tags"] == 1
        # Idempotent second run
        res2 = migrate_duckdb_paper_state_to_sqlite(duck, meta_path)
        assert res2["migrated_order_tags"] == 0

        meta = open_meta_db(meta_path)
        try:
            upsert_paper_trade_tag(
                meta,
                order_id=order.order_id,
                strategy_tag="momentum_pullback",
                discipline_tag="followed_plan",
            )
            row = meta.execute(
                "SELECT strategy_tag, discipline_tag FROM paper_trade_tags WHERE order_id = ?",
                (order.order_id,),
            ).fetchone()
            assert row["strategy_tag"] == "momentum_pullback"
            assert row["discipline_tag"] == "followed_plan"
        finally:
            meta.close()

        # Verify journal tagging & attribution API over filled sell orders
        sell = submit_paper_order(
            duck,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 23),
            instrument_id="600519.SH",
            side="sell",
            quantity=100,
            price=Decimal("110"),
            strategy_ref="momentum_pullback",
        )
    finally:
        duck.close()

    client = TestClient(create_app(settings))
    t_resp = client.put(
        f"/api/v1/workbench/journal/orders/{sell.order_id}/tags",
        json={
            "strategy_tag": "momentum_pullback",
            "discipline_tag": "followed_plan",
            "emotion_tag": "calm",
        },
    )
    assert t_resp.status_code == 200
    attr = client.get("/api/v1/workbench/journal/attribution")
    assert attr.status_code == 200
    payload = attr.json()
    assert payload["closed_trades"] == 1
    assert payload["by_strategy"][0]["label"] == "momentum_pullback"
    assert payload["by_strategy"][0]["win_rate_pct"] == 100.0
    assert payload["by_discipline"][0]["label"] == "followed_plan"
