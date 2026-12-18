from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.storage import initialize_database

_PNG_FIXTURE = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _client(tmp_path: Path) -> TestClient:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    connection.close()
    return TestClient(create_app(settings))


def test_chart_sample_upload_list_image_and_feedback_are_local(tmp_path: Path):
    client = _client(tmp_path)
    response = client.post(
        "/api/v1/patterns/samples",
        files={"file": ("preferred-chart.png", _PNG_FIXTURE, "image/png")},
        data={
            "label": "preferred",
            "instrument_id": "600000.SH",
            "trade_date": "2026-12-18",
            "timeframe": "daily",
            "notes": "breakout with expanding volume",
            "tags": '["breakout", "volume"]',
        },
    )
    assert response.status_code == 201
    sample = response.json()
    assert sample["label"] == "preferred"
    assert sample["instrument_id"] == "600000.SH"
    assert sample["trade_date"] == "2026-12-18"
    assert sample["tags"] == ["breakout", "volume"]
    assert sample["image_url"].endswith(f"/{sample['sample_id']}/image")

    image = client.get(sample["image_url"])
    assert image.status_code == 200
    assert image.content == _PNG_FIXTURE
    assert image.headers["content-type"] == "image/png"

    listing = client.get(
        "/api/v1/patterns/samples",
        params={"label": "preferred", "instrument_id": "600000.SH"},
    )
    assert listing.status_code == 200
    assert listing.json()["count"] == 1

    updated = client.patch(
        f"/api/v1/patterns/samples/{sample['sample_id']}",
        json={"label": "rejected", "notes": "failed follow-through"},
    )
    assert updated.status_code == 200
    assert updated.json()["label"] == "rejected"
    assert updated.json()["notes"] == "failed follow-through"


def test_chart_sample_rejects_non_image_payload_and_invalid_tags(tmp_path: Path):
    client = _client(tmp_path)
    response = client.post(
        "/api/v1/patterns/samples",
        files={"file": ("not-an-image.png", b"plain text", "image/png")},
        data={"label": "preferred"},
    )
    assert response.status_code == 415

    bad_tags = client.post(
        "/api/v1/patterns/samples",
        files={"file": ("chart.png", _PNG_FIXTURE, "image/png")},
        data={"label": "preferred", "tags": '{"not":"a list"}'},
    )
    assert bad_tags.status_code == 422
    stored = tmp_path / "data" / "chart_samples"
    assert not list(stored.glob("*"))
