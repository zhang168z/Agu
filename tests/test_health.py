from fastapi.testclient import TestClient

from agu.main import app


def test_health_endpoint_reports_resource_configuration() -> None:
    client = TestClient(app)
    response = client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["app"] == "agu"
    assert payload["min_free_disk_bytes"] > 0
    assert payload["data_dir"]
