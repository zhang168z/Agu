from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app


def test_health_endpoint_reports_resource_configuration(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        log_level="INFO",
        max_workers=1,
        duckdb_memory_limit="3GB",
        duckdb_threads=2,
        min_free_disk_gb=10,
    )
    client = TestClient(create_app(settings))
    response = client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["app"] == "agu"
    assert payload["min_free_disk_bytes"] == 10 * 1024**3
    assert payload["data_dir"] == str(settings.data_dir)
    assert payload["data_dir_exists"] is False


def test_app_serves_built_frontend_when_dist_is_configured(
    tmp_path: Path, monkeypatch
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><html><body>Agu dashboard fixture</body></html>",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGU_WEB_DIST_DIR", str(dist))
    settings = Settings(
        data_dir=tmp_path / "data",
        log_level="INFO",
        max_workers=1,
        duckdb_memory_limit="3GB",
        duckdb_threads=2,
        min_free_disk_gb=10,
    )
    client = TestClient(create_app(settings))

    page = client.get("/")
    health = client.get("/healthz")

    assert page.status_code == 200
    assert "Agu dashboard fixture" in page.text
    assert health.status_code == 200
