from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app


def make_settings(data_dir: Path) -> Settings:
    return Settings(
        data_dir=data_dir,
        log_level="INFO",
        max_workers=1,
        duckdb_memory_limit="512MB",
        duckdb_threads=1,
        min_free_disk_gb=1,
    )


def test_storage_plan_does_not_create_data_directory(tmp_path: Path) -> None:
    data_dir = tmp_path / "not-created"
    client = TestClient(create_app(make_settings(data_dir)))

    response = client.get("/api/v1/system/storage/plan")

    assert response.status_code == 200
    payload = response.json()
    assert payload["data_dir_exists"] is False
    assert payload["database_exists"] is False
    assert payload["can_initialize"] is True
    assert payload["required_free_disk_bytes"] == 1024**3 + 1024**2
    assert not data_dir.exists()


def test_storage_initialize_creates_versioned_database(tmp_path: Path) -> None:
    data_dir = tmp_path / "market-data"
    client = TestClient(create_app(make_settings(data_dir)))

    response = client.post("/api/v1/system/storage/initialize")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ready"
    assert payload["schema_version"] == 14
    assert "daily_bars" in payload["tables"]
    assert "index_daily_bar_versions" in payload["tables"]
    assert (data_dir / "agu.duckdb").is_file()
    assert client.get("/api/v1/system/storage/plan").json()["database_exists"] is True
