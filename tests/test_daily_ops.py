from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.daily_ops import (
    generate_daily_ops_report,
    list_daily_ops_reports,
    read_daily_ops_report,
)
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.reference_data import Instrument, import_instruments
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_daily_ops_report_generation_listing_and_api(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    query_asof = datetime.now(UTC) + timedelta(minutes=1)
    start = date(2026, 11, 1)
    try:
        import_instruments(
            db,
            [Instrument("600519.SH", "600519", "SH", "贵州茅台", "stock", "active", asof)],
            source="fqgate",
            batch_id="inst1",
        )
        bars = [
            DailyBar(
                "600519.SH",
                start + timedelta(days=i),
                Decimal(f"{100 + i:.2f}"),
                Decimal(f"{101 + i:.2f}"),
                Decimal(f"{99 + i:.2f}"),
                Decimal(f"{100 + i:.2f}"),
                1000,
                Decimal("100000"),
                asof,
            )
            for i in range(25)
        ]
        ingest_daily_bars(db, bars, source="fqgate", batch_id="bars1")
        idx_bars = [
            IndexBar(
                "000300.SH",
                b.trade_date,
                Decimal("4000"),
                Decimal("4020"),
                Decimal("3990"),
                Decimal("4000"),
                10000,
                Decimal("1000000"),
                asof,
            )
            for b in bars
        ]
        import_index_bars(db, idx_bars, source="fqgate", batch_id="idx1")
    finally:
        db.close()

    end_date = bars[-1].trade_date
    summary = generate_daily_ops_report(
        settings, trade_date=end_date, asof=query_asof, top_n=1
    )
    assert Path(summary.markdown_path).is_file()
    assert Path(summary.json_path).is_file()
    assert summary.top_instruments == ("600519.SH",)
    assert "贵州茅台" in summary.markdown_content

    listed = list_daily_ops_reports(settings)
    assert len(listed) == 1
    assert listed[0].filename == summary.markdown_filename
    assert read_daily_ops_report(settings, summary.markdown_filename).startswith("# Agu")

    client = TestClient(create_app(settings))
    assert client.get("/api/v1/research/daily-reports").status_code == 200
    r_file = client.get(f"/api/v1/research/daily-reports/{summary.markdown_filename}")
    assert r_file.status_code == 200
    assert "贵州茅台" in r_file.json()["markdown_content"]
    assert client.get("/api/v1/research/daily-reports/..secret.md").status_code == 422
    missing_resp = client.get("/api/v1/research/daily-reports/daily_report_1999-01-01.md")
    assert missing_resp.status_code == 404
