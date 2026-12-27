from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.reference_data import Instrument, import_instruments
from agu.research_agents import generate_multi_agent_research_report
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_multi_agent_research_report_and_evidence_audit(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    query_asof = datetime.now(UTC) + timedelta(minutes=1)
    start = date(2026, 9, 1)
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
                2000 if i == 64 else 1000,
                Decimal("200000"),
                asof,
            )
            for i in range(65)
        ]
        ingest_daily_bars(db, bars, source="fqgate", batch_id="bars1")
        idx_bars = [
            IndexBar(
                idx_id,
                b.trade_date,
                Decimal("4000"),
                Decimal("4020"),
                Decimal("3990"),
                Decimal("4000"),
                10000,
                Decimal("1000000"),
                asof,
            )
            for idx_id in ("000001.SH", "000300.SH", "399001.SZ", "399006.SZ")
            for b in bars
        ]
        import_index_bars(db, idx_bars, source="fqgate", batch_id="idx1")

        report = generate_multi_agent_research_report(
            db,
            instrument_id="600519.SH",
            trade_date=bars[-1].trade_date,
            asof=query_asof,
            benchmark_index_id="000300.SH",
        )
        assert report.audit.passed is True
        assert report.audit.dangling_citations == ()
        assert len(report.analyst_opinions) == 4
        fund_op = next(op for op in report.analyst_opinions if op.role_id == "fundamental_analyst")
        assert fund_op.stance == "insufficient_data"
        assert "贵州茅台" in report.markdown_report
        assert "## 证据溯源表" in report.markdown_report
    finally:
        db.close()

    client = TestClient(create_app(settings))
    resp = client.post(
        "/api/v1/research/reports/generate",
        json={
            "instrument_id": "600519.SH",
            "trade_date": bars[-1].trade_date.isoformat(),
            "asof": query_asof.isoformat(),
        },
    )
    assert resp.status_code == 200
    assert resp.json()["audit"]["passed"] is True

    missing = client.post(
        "/api/v1/research/reports/generate",
        json={
            "instrument_id": "999999.SH",
            "trade_date": bars[-1].trade_date.isoformat(),
            "asof": query_asof.isoformat(),
        },
    )
    assert missing.status_code == 200
    assert missing.json()["overall_stance"] == "insufficient_data"

    bad = client.post(
        "/api/v1/research/reports/generate",
        json={
            "instrument_id": "600519.SH",
            "trade_date": bars[-1].trade_date.isoformat(),
            "asof": "2026-12-20T09:00:00",
        },
    )
    assert bad.status_code == 422


def test_research_report_returns_409_when_uninitialized(tmp_path: Path) -> None:
    client = TestClient(create_app(_settings(tmp_path)))
    resp = client.post(
        "/api/v1/research/reports/generate",
        json={
            "instrument_id": "600519.SH",
            "trade_date": "2026-12-25",
            "asof": "2026-12-27T15:00:00+08:00",
        },
    )
    assert resp.status_code == 409
