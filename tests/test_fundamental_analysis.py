from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.financial_reports import FinancialReport, FinancialReportVersion, ingest_financial_reports
from agu.fundamental_analysis import build_fundamental_snapshot
from agu.main import create_app
from agu.storage import initialize_database


def _version(
    statement_type: str,
    period_end: date,
    period_basis: str,
    metrics: dict[str, str],
    *,
    source: str = "provider-a",
    announcement_at: datetime | None = None,
    source_asof: datetime | None = None,
) -> FinancialReportVersion:
    published = announcement_at or datetime(2026, 12, 1, tzinfo=UTC)
    available = source_asof or datetime(2026, 12, 1, 1, tzinfo=UTC)
    return FinancialReportVersion(
        instrument_id="600000.SH",
        statement_type=statement_type,
        period_end=period_end,
        period_basis=period_basis,
        announcement_at=published,
        currency="CNY",
        metrics={key: Decimal(value) for key, value in metrics.items()},
        source=source,
        source_asof=available,
    )


def _ttm_reports() -> list[FinancialReportVersion]:
    reports = [
        _version(
            "income", date(2024, 9, 30), "ytd",
            {"revenue": "700", "parent_net_profit": "70"},
        ),
        _version(
            "income", date(2024, 12, 31), "annual",
            {"revenue": "1000", "parent_net_profit": "100"},
        ),
        _version(
            "income", date(2025, 9, 30), "ytd",
            {"revenue": "750", "parent_net_profit": "75"},
        ),
        _version(
            "income", date(2025, 12, 31), "annual",
            {"revenue": "1100", "parent_net_profit": "110"},
        ),
        _version(
            "income", date(2026, 9, 30), "ytd",
            {"revenue": "900", "parent_net_profit": "90"},
        ),
        _version("cashflow", date(2025, 9, 30), "ytd", {"operating_cash_flow": "70"}),
        _version("cashflow", date(2025, 12, 31), "annual", {"operating_cash_flow": "120"}),
        _version("cashflow", date(2026, 9, 30), "ytd", {"operating_cash_flow": "80"}),
        _version(
            "balance", date(2026, 9, 30), "quarter",
            {"total_assets": "1000", "total_liabilities": "600", "parent_equity": "400"},
        ),
        _version(
            "indicator", date(2026, 9, 30), "quarter",
            {"roe_pct": "12", "gross_margin_pct": "30"},
        ),
    ]
    return reports


def test_fundamental_snapshot_derives_ttm_yoy_and_balance_sheet_ratios():
    asof = datetime(2026, 12, 18, 12, tzinfo=UTC)
    result = build_fundamental_snapshot(
        _ttm_reports(),
        instrument_id="600000.SH",
        source="provider-a",
        asof=asof,
    )
    assert result.latest_income_period == date(2026, 9, 30)
    assert result.revenue_ttm == Decimal("1250")
    assert result.parent_net_profit_ttm == Decimal("125")
    assert result.operating_cash_flow_ttm == Decimal("130")
    assert result.revenue_yoy_pct.quantize(Decimal("0.01")) == Decimal("19.05")
    assert result.parent_net_profit_yoy_pct.quantize(Decimal("0.01")) == Decimal("19.05")
    assert result.debt_to_asset_pct == Decimal("60")
    assert result.cashflow_to_profit_ratio == Decimal("1.04")
    assert result.roe_pct == Decimal("12")
    assert result.gross_margin_pct == Decimal("30")
    assert result.net_margin_pct == Decimal("10")
    assert result.data_quality == "ready"
    assert result.quality_profile == "no_rule_flags"
    assert result.quality_flags == ()


def test_fundamental_snapshot_excludes_future_and_foreign_source_reports():
    reports = _ttm_reports()
    reports.append(
        _version(
            "income",
            date(2026, 12, 31),
            "annual",
            {"revenue": "9999", "parent_net_profit": "999"},
            announcement_at=datetime(2027, 3, 1, tzinfo=UTC),
            source_asof=datetime(2027, 3, 1, 1, tzinfo=UTC),
        )
    )
    reports.append(
        _version(
            "income",
            date(2026, 12, 31),
            "annual",
            {"revenue": "8888", "parent_net_profit": "888"},
            source="other-provider",
        )
    )
    result = build_fundamental_snapshot(
        reports,
        instrument_id="600000.SH",
        source="provider-a",
        asof=datetime(2026, 12, 18, 12, tzinfo=UTC),
    )
    assert result.latest_income_period == date(2026, 9, 30)
    assert result.revenue_ttm == Decimal("1250")
    assert "reports_after_asof_or_from_another_source_excluded" in result.warnings


def test_quarterly_ttm_requires_four_complete_quarters():
    reports = [
        _version(
            "income", date(2025, 12, 31), "quarter",
            {"revenue": "50", "parent_net_profit": "5"},
        ),
        _version(
            "income", date(2026, 3, 31), "quarter",
            {"revenue": "60", "parent_net_profit": "6"},
        ),
        _version(
            "income", date(2026, 6, 30), "quarter",
            {"revenue": "70", "parent_net_profit": "7"},
        ),
        _version(
            "income", date(2026, 9, 30), "quarter",
            {"revenue": "80", "parent_net_profit": "8"},
        ),
    ]
    result = build_fundamental_snapshot(
        reports,
        instrument_id="600000.SH",
        source="provider-a",
        asof=datetime(2026, 12, 18, 12, tzinfo=UTC),
    )
    assert result.revenue_ttm == Decimal("260")
    assert result.parent_net_profit_ttm == Decimal("26")




def test_fundamental_quality_flags_expose_cashflow_and_balance_sheet_risks():
    reports = _ttm_reports()
    reports = [
        replace(
            report,
            metrics={
                **report.metrics,
                **(
                    {"operating_cash_flow": Decimal("-100")}
                    if report.statement_type == "cashflow"
                    and report.period_end == date(2026, 9, 30)
                    else {}
                ),
                **(
                    {
                        "total_liabilities": Decimal("800"),
                        "parent_equity": Decimal("0"),
                    }
                    if report.statement_type == "balance"
                    else {}
                ),
            },
        )
        for report in reports
    ]
    result = build_fundamental_snapshot(
        reports,
        instrument_id="600000.SH",
        source="provider-a",
        asof=datetime(2026, 12, 18, 12, tzinfo=UTC),
    )

    assert result.cashflow_to_profit_ratio < 0
    assert result.quality_profile == "multiple_flags"
    assert set(result.quality_flags) == {
        "negative_operating_cash_flow_with_positive_profit",
        "high_debt_to_asset_ratio",
        "non_positive_parent_equity",
    }


def test_fundamental_quality_flags_material_revenue_and_profit_contraction():
    reports = _ttm_reports()
    reports = [
        replace(
            report,
            metrics={
                **report.metrics,
                **(
                    {"revenue": Decimal("500"), "parent_net_profit": Decimal("-100")}
                    if report.statement_type == "income"
                    and report.period_end == date(2026, 9, 30)
                    else {}
                ),
            },
        )
        for report in reports
    ]
    result = build_fundamental_snapshot(
        reports,
        instrument_id="600000.SH",
        source="provider-a",
        asof=datetime(2026, 12, 18, 12, tzinfo=UTC),
    )

    assert "non_positive_ttm_parent_profit" in result.quality_flags
    assert "material_revenue_contraction" in result.quality_flags
    assert "material_profit_contraction" in result.quality_flags
    assert result.quality_profile == "multiple_flags"


def test_fundamental_analysis_api_returns_asof_snapshot(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    reports = [
        FinancialReport(
            instrument_id="600000.SH",
            statement_type="income",
            period_end="2025-12-31",
            period_basis="annual",
            announcement_at=datetime(2026, 4, 20, 7, tzinfo=UTC),
            source_asof=datetime(2026, 4, 20, 8, tzinfo=UTC),
            metrics={"revenue": "1000", "parent_net_profit": "100"},
        ),
        FinancialReport(
            instrument_id="600000.SH",
            statement_type="balance",
            period_end="2025-12-31",
            period_basis="annual",
            announcement_at=datetime(2026, 4, 20, 7, tzinfo=UTC),
            source_asof=datetime(2026, 4, 20, 8, tzinfo=UTC),
            metrics={
                "total_assets": "500",
                "total_liabilities": "300",
                "parent_equity": "200",
            },
        ),
        FinancialReport(
            instrument_id="600000.SH",
            statement_type="cashflow",
            period_end="2025-12-31",
            period_basis="annual",
            announcement_at=datetime(2026, 4, 20, 7, tzinfo=UTC),
            source_asof=datetime(2026, 4, 20, 8, tzinfo=UTC),
            metrics={"operating_cash_flow": "150"},
        ),
        FinancialReport(
            instrument_id="600000.SH",
            statement_type="indicator",
            period_end="2025-12-31",
            period_basis="annual",
            announcement_at=datetime(2026, 4, 20, 7, tzinfo=UTC),
            source_asof=datetime(2026, 4, 20, 8, tzinfo=UTC),
            metrics={"roe_pct": "10", "gross_margin_pct": "30", "net_margin_pct": "10"},
        ),
    ]
    try:
        ingest_financial_reports(
            connection,
            reports,
            source="provider-a",
            batch_id="fundamental-api",
        )
        connection.execute(
            "UPDATE financial_report_versions SET ingested_at = source_asof"
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    response = client.get(
        "/api/v1/market-data/fundamentals/analysis/asof",
        params={
            "source": "provider-a",
            "instrument_id": "600000.SH",
            "asof": "2026-04-21T09:00:00+00:00",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["data_quality"] == "ready"
    assert payload["quality_profile"] == "no_rule_flags"
    assert payload["quality_flags"] == []
    assert Decimal(payload["revenue_ttm"]) == Decimal("1000")
    assert Decimal(payload["debt_to_asset_pct"]) == Decimal("60")
    assert payload["ambiguous_keys"] == 0
