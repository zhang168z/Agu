from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.meta_store import default_meta_db_path, get_meta_db_health


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_sqlite_wal_meta_store_and_workbench_api(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db_path = default_meta_db_path(settings.data_dir)
    # Read-only health check before initialization must not create the file.
    missing_health = get_meta_db_health(db_path, create_if_missing=False)
    assert missing_health["exists"] is False
    assert not db_path.exists()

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

    # Sync jobs endpoint is read-only
    jobs = client.get("/api/v1/workbench/sync/jobs")
    assert jobs.status_code == 200
    assert jobs.json()["count"] == 0

    # Delete watchlist item
    w_del = client.delete("/api/v1/workbench/watchlists/leader/600519.SH")
    assert w_del.status_code == 200
    assert w_del.json()["deleted"] is True


def test_workbench_health_does_not_create_data_dir_on_cold_start(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    resp = client.get("/api/v1/workbench/health")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["meta_sqlite"]["exists"] is False
    assert payload["duckdb_exists"] is False
    assert not settings.data_dir.exists()
