"""Point-in-time fundamental snapshot calculations from normalized reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from agu.financial_reports import FinancialReportVersion


@dataclass(frozen=True, slots=True)
class FundamentalSnapshot:
    instrument_id: str
    source: str
    asof: datetime
    report_count: int
    latest_income_period: date | None
    report_age_days: int | None
    data_quality: str
    quality_profile: str
    quality_flags: tuple[str, ...]
    revenue_ttm: Decimal | None
    revenue_yoy_pct: Decimal | None
    parent_net_profit_ttm: Decimal | None
    parent_net_profit_yoy_pct: Decimal | None
    operating_cash_flow_ttm: Decimal | None
    cashflow_to_profit_ratio: Decimal | None
    total_assets: Decimal | None
    total_liabilities: Decimal | None
    parent_equity: Decimal | None
    debt_to_asset_pct: Decimal | None
    roe_pct: Decimal | None
    gross_margin_pct: Decimal | None
    net_margin_pct: Decimal | None
    warnings: tuple[str, ...]


def _quarter_end(value: date) -> date:
    if value.month <= 3:
        return date(value.year, 3, 31)
    if value.month <= 6:
        return date(value.year, 6, 30)
    if value.month <= 9:
        return date(value.year, 9, 30)
    return date(value.year, 12, 31)


def _previous_quarter(value: date) -> date:
    current = _quarter_end(value)
    if current.month == 3:
        return date(current.year - 1, 12, 31)
    if current.month == 6:
        return date(current.year, 3, 31)
    if current.month == 9:
        return date(current.year, 6, 30)
    return date(current.year, 9, 30)


def _report_index(
    reports: list[FinancialReportVersion],
    statement_type: str,
) -> dict[date, FinancialReportVersion]:
    return {
        report.period_end: report
        for report in reports
        if report.statement_type == statement_type
    }


def _metric(
    report: FinancialReportVersion | None,
    name: str,
) -> Decimal | None:
    if report is None:
        return None
    return report.metrics.get(name)


def _ttm_value(
    index: dict[date, FinancialReportVersion],
    metric_name: str,
    period_end: date,
) -> Decimal | None:
    report = index.get(period_end)
    value = _metric(report, metric_name)
    if report is None or value is None:
        return None

    if report.period_basis == "annual" and period_end.month == 12:
        return value

    if report.period_basis == "ytd":
        prior_year_end = date(period_end.year - 1, 12, 31)
        prior_year_same_period = period_end.replace(year=period_end.year - 1)
        prior_annual = _metric(index.get(prior_year_end), metric_name)
        prior_ytd_report = index.get(prior_year_same_period)
        prior_ytd = _metric(prior_ytd_report, metric_name)
        if (
            prior_annual is None
            or prior_ytd is None
            or prior_ytd_report is None
            or prior_ytd_report.period_basis != "ytd"
        ):
            return None
        return prior_annual + value - prior_ytd

    if report.period_basis == "quarter":
        total = Decimal("0")
        current = _quarter_end(period_end)
        for _ in range(4):
            quarter_report = index.get(current)
            quarter_value = _metric(quarter_report, metric_name)
            if quarter_report is None or quarter_value is None:
                return None
            if quarter_report.period_basis != "quarter":
                return None
            total += quarter_value
            current = _previous_quarter(current)
        return total

    return None


def _growth(current: Decimal | None, previous: Decimal | None) -> Decimal | None:
    if current is None or previous is None or previous == 0:
        return None
    return (current / previous - Decimal("1")) * Decimal("100")


def build_fundamental_snapshot(
    reports: list[FinancialReportVersion],
    *,
    instrument_id: str,
    source: str,
    asof: datetime,
) -> FundamentalSnapshot:
    """Calculate conservative TTM and balance-sheet metrics from as-of report versions."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    instrument_id = instrument_id.strip()
    source = source.strip()
    if not instrument_id:
        raise ValueError("instrument_id cannot be empty")
    if not source:
        raise ValueError("source cannot be empty")
    if any(report.instrument_id != instrument_id for report in reports):
        raise ValueError("all reports must belong to the requested instrument")
    cutoff = asof.astimezone(UTC)
    eligible_reports = [
        report
        for report in reports
        if report.source == source
        and report.period_end <= cutoff.date()
        and report.announcement_at <= cutoff
        and report.source_asof <= cutoff
    ]
    excluded_reports = len(reports) - len(eligible_reports)
    reports = eligible_reports
    income = _report_index(reports, "income")
    cashflow = _report_index(reports, "cashflow")
    balance = _report_index(reports, "balance")
    indicators = _report_index(reports, "indicator")
    latest_income_period = max(income) if income else None
    warnings: list[str] = []
    if excluded_reports:
        warnings.append("reports_after_asof_or_from_another_source_excluded")

    revenue_ttm = None
    revenue_yoy = None
    profit_ttm = None
    profit_yoy = None
    cashflow_ttm = None
    if latest_income_period is not None:
        revenue_ttm = _ttm_value(income, "revenue", latest_income_period)
        profit_ttm = _ttm_value(income, "parent_net_profit", latest_income_period)
        previous_period = latest_income_period.replace(
            year=latest_income_period.year - 1
        )
        revenue_yoy = _growth(
            revenue_ttm,
            _ttm_value(income, "revenue", previous_period),
        )
        profit_yoy = _growth(
            profit_ttm,
            _ttm_value(income, "parent_net_profit", previous_period),
        )
        if revenue_ttm is None:
            warnings.append("revenue_ttm_unavailable_or_incomplete_period_basis")
        if profit_ttm is None:
            warnings.append("parent_net_profit_ttm_unavailable_or_incomplete_period_basis")
        if revenue_yoy is None:
            warnings.append("revenue_yoy_unavailable_without_comparable_prior_ttm")
        if profit_yoy is None:
            warnings.append("profit_yoy_unavailable_without_comparable_prior_ttm")
    else:
        warnings.append("income_statement_not_available")

    latest_cashflow_period = max(cashflow) if cashflow else None
    if latest_cashflow_period is not None:
        cashflow_ttm = _ttm_value(
            cashflow,
            "operating_cash_flow",
            latest_cashflow_period,
        )
        if cashflow_ttm is None:
            warnings.append("operating_cash_flow_ttm_unavailable_or_incomplete_period_basis")
    else:
        warnings.append("cashflow_statement_not_available")

    latest_balance_period = max(balance) if balance else None
    latest_balance = balance.get(latest_balance_period) if latest_balance_period else None
    total_assets = _metric(latest_balance, "total_assets")
    total_liabilities = _metric(latest_balance, "total_liabilities")
    parent_equity = _metric(latest_balance, "parent_equity")
    debt_to_asset = None
    if total_assets is not None and total_assets > 0 and total_liabilities is not None:
        debt_to_asset = total_liabilities / total_assets * Decimal("100")

    latest_indicator_period = max(indicators) if indicators else None
    latest_indicators = (
        indicators.get(latest_indicator_period) if latest_indicator_period else None
    )
    roe = _metric(latest_indicators, "roe_pct")
    gross_margin = _metric(latest_indicators, "gross_margin_pct")
    net_margin = _metric(latest_indicators, "net_margin_pct")
    if net_margin is None and revenue_ttm and profit_ttm is not None:
        net_margin = profit_ttm / revenue_ttm * Decimal("100")

    cashflow_to_profit = None
    if cashflow_ttm is not None and profit_ttm is not None and profit_ttm > 0:
        cashflow_to_profit = cashflow_ttm / profit_ttm

    report_age = (
        (cutoff.date() - latest_income_period).days
        if latest_income_period is not None
        else None
    )
    if report_age is not None and report_age > 180:
        data_quality = "stale"
        warnings.append("latest_income_report_older_than_180_days")
    elif latest_income_period is None:
        data_quality = "missing"
    elif any(
        value is None
        for value in (
            revenue_ttm,
            profit_ttm,
            cashflow_ttm,
            total_assets,
            total_liabilities,
        )
    ):
        data_quality = "partial"
        if total_assets is None or total_liabilities is None:
            warnings.append("latest_balance_sheet_fields_incomplete")
    else:
        data_quality = "ready"

    quality_flags: list[str] = []
    if profit_ttm is not None and profit_ttm <= 0:
        quality_flags.append("non_positive_ttm_parent_profit")
    if parent_equity is not None and parent_equity <= 0:
        quality_flags.append("non_positive_parent_equity")
    if debt_to_asset is not None and debt_to_asset > Decimal("70"):
        quality_flags.append("high_debt_to_asset_ratio")
    if profit_ttm is not None and profit_ttm > 0 and cashflow_ttm is not None:
        if cashflow_ttm < 0:
            quality_flags.append("negative_operating_cash_flow_with_positive_profit")
        elif cashflow_to_profit is not None and cashflow_to_profit < Decimal("0.5"):
            quality_flags.append("weak_operating_cash_flow_conversion")
    if revenue_yoy is not None and revenue_yoy < Decimal("-10"):
        quality_flags.append("material_revenue_contraction")
    if profit_yoy is not None and profit_yoy < Decimal("-10"):
        quality_flags.append("material_profit_contraction")
    if report_age is not None and report_age > 180:
        quality_flags.append("stale_financial_reports")

    if data_quality == "missing":
        quality_profile = "insufficient_data"
    elif data_quality == "stale":
        quality_profile = "stale_data"
    elif data_quality == "partial":
        quality_profile = "limited_data"
    elif not quality_flags:
        quality_profile = "no_rule_flags"
    elif len(quality_flags) == 1:
        quality_profile = "watch"
    else:
        quality_profile = "multiple_flags"

    return FundamentalSnapshot(
        instrument_id=instrument_id,
        source=source,
        asof=cutoff,
        report_count=len(reports),
        latest_income_period=latest_income_period,
        report_age_days=report_age,
        data_quality=data_quality,
        quality_profile=quality_profile,
        quality_flags=tuple(quality_flags),
        revenue_ttm=revenue_ttm,
        revenue_yoy_pct=revenue_yoy,
        parent_net_profit_ttm=profit_ttm,
        parent_net_profit_yoy_pct=profit_yoy,
        operating_cash_flow_ttm=cashflow_ttm,
        cashflow_to_profit_ratio=cashflow_to_profit,
        total_assets=total_assets,
        total_liabilities=total_liabilities,
        parent_equity=parent_equity,
        debt_to_asset_pct=debt_to_asset,
        roe_pct=roe,
        gross_margin_pct=gross_margin,
        net_margin_pct=net_margin,
        warnings=tuple(warnings),
    )
