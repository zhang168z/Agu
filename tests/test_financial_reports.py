from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agu.config import Settings
from agu.financial_reports import (
    FinancialReport,
    ingest_financial_reports,
    query_financial_reports_asof,
)
from agu.main import create_app
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def _report(
    *,
    announcement: str = "2026-04-20T07:00:00+00:00",
    source_asof: str = "2026-04-20T08:00:00+00:00",
    revenue: str = "100.00",
) -> FinancialReport:
    return FinancialReport(
        instrument_id="600000.SH",
        statement_type="income",
        period_end="2025-12-31",
        period_basis="annual",
        announcement_at=datetime.fromisoformat(announcement),
        source_asof=datetime.fromisoformat(source_asof),
        metrics={
            "revenue": revenue,
            "parent_net_profit": "10.00",
            "basic_eps": Decimal("0.50"),
        },
    )


def test_financial_reports_obey_announcement_and_source_asof_cutoffs(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        ingest_financial_reports(
            connection,
            [_report()],
            source="provider-a",
            batch_id="annual-original",
        )
        ingest_financial_reports(
            connection,
            [
                _report(
                    announcement="2026-05-01T07:30:00+00:00",
                    source_asof="2026-05-01T08:00:00+00:00",
                    revenue="90.00",
                )
            ],
            source="provider-a",
            batch_id="annual-restated",
        )
        connection.execute(
            "UPDATE financial_report_versions SET ingested_at = source_asof"
        )
        ingest_financial_reports(
            connection,
            [
                _report(
                    announcement="2026-04-20T07:00:00+00:00",
                    source_asof="2026-04-21T08:00:00+00:00",
                    revenue="95.00",
                )
            ],
            source="provider-a",
            batch_id="late-arrival",
        )
        before_announcement = query_financial_reports_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 4, 20, 6, 59, tzinfo=UTC),
        )
        before_restatement = query_financial_reports_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 4, 25, 12, tzinfo=UTC),
        )
        after_restatement = query_financial_reports_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 5, 2, 12, tzinfo=UTC),
        )
        assert before_announcement.items == ()
        assert before_restatement.items[0].metrics["revenue"] == Decimal("100")
        assert after_restatement.items[0].metrics["revenue"] == Decimal("90")
        assert after_restatement.items[0].announcement_at == datetime(
            2026, 5, 1, 7, 30, tzinfo=UTC
        )
    finally:
        connection.close()


def test_financial_report_latest_same_timestamp_conflict_is_excluded(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        ingest_financial_reports(
            connection,
            [_report(revenue="100"), _report(revenue="101")],
            source="provider-a",
            batch_id="conflicting-report",
        )
        connection.execute(
            "UPDATE financial_report_versions SET ingested_at = source_asof"
        )
        result = query_financial_reports_asof(
            connection,
            source="provider-a",
            asof=datetime(2026, 4, 21, tzinfo=UTC),
        )
        assert result.items == ()
        assert result.ambiguous_keys == 1
    finally:
        connection.close()


def test_financial_report_validation_rolls_back_invalid_batch(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    invalid = FinancialReport(
        instrument_id="600000.SH",
        statement_type="income",
        period_end="2025-12-31",
        period_basis="annual",
        announcement_at=datetime(2026, 4, 20, 7, tzinfo=UTC),
        source_asof=datetime(2026, 4, 20, 8, tzinfo=UTC),
        metrics={"future_magic_metric": 1},
    )
    try:
        with pytest.raises(ValueError, match="unsupported financial metric"):
            ingest_financial_reports(
                connection,
                [_report(), invalid],
                source="provider-a",
                batch_id="invalid-financial-batch",
                batch_size=1,
            )
        assert connection.execute(
            "SELECT COUNT(*) FROM financial_report_versions"
        ).fetchone()[0] == 0
        status = connection.execute(
            "SELECT status FROM data_batches WHERE batch_id='invalid-financial-batch'"
        ).fetchone()[0]
        assert status == "failed"
    finally:
        connection.close()


def test_financial_report_api_exposes_point_in_time_versions(tmp_path: Path):
    settings = _settings(tmp_path)
    connection = initialize_database(settings)
    try:
        ingest_financial_reports(
            connection,
            [_report()],
            source="provider-a",
            batch_id="api-financial-report",
        )
        connection.execute(
            "UPDATE financial_report_versions SET ingested_at = source_asof"
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/fundamentals/reports/asof",
        params={
            "source": "provider-a",
            "asof": "2026-04-21T09:00:00+00:00",
            "instrument_id": "600000.SH",
            "statement_type": "income",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["ambiguous_keys"] == 0
    assert Decimal(payload["items"][0]["metrics"]["revenue"]) == Decimal("100")
    assert "announcement" in payload["history_basis"]

    naive = client.get(
        "/api/v1/market-data/fundamentals/reports/asof",
        params={"source": "provider-a", "asof": "2026-04-21T09:00:00"},
    )
    assert naive.status_code == 422
