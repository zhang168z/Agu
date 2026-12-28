from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.financial_reports import FinancialReport, ingest_financial_reports
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def _make_sessions(end_date: date, count: int) -> list[date]:
    days: list[date] = []
    cursor = end_date
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    days.reverse()
    return days


def _seed_late_ingest_db(tmp_path: Path) -> tuple[Settings, date, datetime]:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    trade_date = date(2026, 12, 18)
    source_asof = datetime(2026, 12, 20, 13, 26, 34, 273000, tzinfo=UTC)
    ingested_at = datetime(2026, 12, 20, 13, 26, 34, 276000, tzinfo=UTC)
    sessions = _make_sessions(trade_date, 65)

    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600519.SH", "600519", "SH", "贵州茅台", "stock", "active",
                    source_asof, date(2001, 8, 27),
                ),
            ],
            source="master-test",
            batch_id="m-1",
        )
        cal_rows: list[TradingSession] = []
        for idx, d in enumerate(sessions):
            prev_d = sessions[idx - 1] if idx > 0 else None
            cal_rows.append(TradingSession("SH", d, True, prev_d, source_asof))
            cal_rows.append(TradingSession("SZ", d, True, prev_d, source_asof))
        import_trading_calendar(connection, cal_rows, source="cal-test", batch_id="c-1")

        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    "600519.SH", "SH", "MAIN", "NORMAL",
                    date(2001, 8, 27), source_asof, date(2001, 8, 27),
                ),
            ],
            source="inferred_code_rule",
            batch_id="cls-1",
        )

        bars = []
        idx_bars = []
        for i, d in enumerate(sessions):
            close = Decimal("1500.00") + Decimal(i) * Decimal("2.00")
            bars.append(
                DailyBar(
                    instrument_id="600519.SH",
                    trade_date=d,
                    open=close - Decimal("1.00"),
                    high=close + Decimal("3.00"),
                    low=close - Decimal("2.00"),
                    close=close,
                    volume=2_000_000,
                    turnover=close * Decimal("2000000"),
                    source_asof=source_asof,
                )
            )
            idx_close = Decimal("3800.00") + Decimal(i) * Decimal("1.00")
            idx_bars.append(
                IndexBar(
                    index_id="000300.SH",
                    trade_date=d,
                    open=idx_close - Decimal("1.00"),
                    high=idx_close + Decimal("2.00"),
                    low=idx_close - Decimal("2.00"),
                    close=idx_close,
                    volume=100_000_000,
                    turnover=Decimal("10000000000"),
                    source_asof=source_asof,
                )
            )
        ingest_daily_bars(connection, bars, source="fqgate", batch_id="b-1")
        import_index_bars(connection, idx_bars, source="fqgate", batch_id="idx-1")

        ingest_financial_reports(
            connection,
            [
                FinancialReport(
                    instrument_id="600519.SH",
                    statement_type="income",
                    period_end=date(2026, 9, 30),
                    period_basis="ytd",
                    announcement_at=datetime(2026, 10, 25, 0, 0, tzinfo=UTC),
                    currency="CNY",
                    metrics={"revenue": "120000000000", "parent_net_profit": "60000000000"},
                    source_asof=source_asof,
                ),
            ],
            source="baostock",
            batch_id="fin-1",
        )

        # Simulate ingested_at 3ms later than source_asof (matching real F:\AguData)
        naive_ingested = ingested_at.replace(tzinfo=None)
        for table in (
            "instrument_master_versions",
            "trade_calendar_versions",
            "instrument_classifications",
            "daily_bar_versions",
            "index_daily_bar_versions",
            "financial_report_versions",
        ):
            connection.execute(f"UPDATE {table} SET ingested_at = ?", [naive_ingested])
    finally:
        connection.close()
    return settings, trade_date, source_asof


def test_late_ingest_asof_summary_and_pit_guardrails(tmp_path: Path) -> None:
    settings, trade_date, _source_asof = _seed_late_ingest_db(tmp_path)
    client = TestClient(create_app(settings))

    # Summary exposes calendar_exchanges, financial_sources, unknown_listing_date_count
    summary = client.get("/api/v1/market-data/summary")
    assert summary.status_code == 200, summary.text
    s_json = summary.json()
    assert s_json["calendar_exchanges"] == ["SH", "SZ"]
    assert s_json["financial_sources"] == ["baostock"]
    assert s_json["unknown_listing_date_count"] == 0

    late_asof = "2026-12-20T23:59:00Z"
    pit_early_asof = f"{trade_date.isoformat()}T15:30:00+08:00"

    # Latest / post-ingest cutoff sees backfilled data
    scan_ok = client.post(
        "/api/v1/market-data/screening/scan",
        json={"trade_date": trade_date.isoformat(), "asof": late_asof, "limit": 20},
    )
    assert scan_ok.status_code == 200, scan_ok.text
    assert scan_ok.json()["matched_count"] > 0

    screen_ok = client.get(
        f"/api/v1/market-data/screening/technical?trade_date={trade_date.isoformat()}"
        f"&asof={late_asof}&limit=20&lookback_sessions=60&allow_late_snapshot=true"
    )
    assert screen_ok.status_code == 200, screen_ok.text
    assert screen_ok.json()["observed_instruments"] > 0

    # Optional source auto-selects sole source "baostock"
    fin_ok = client.get(
        f"/api/v1/market-data/fundamentals/analysis/asof?instrument_id=600519.SH&asof={late_asof}"
    )
    assert fin_ok.status_code == 200, fin_ok.text
    assert fin_ok.json()["source"] == "baostock"
    assert fin_ok.json()["report_count"] == 1

    research_ok = client.post(
        "/api/v1/research/reports/generate",
        json={
            "instrument_id": "600519.SH",
            "trade_date": trade_date.isoformat(),
            "asof": late_asof,
            "benchmark_index_id": "000300.SH",
        },
    )
    assert research_ok.status_code == 200, research_ok.text
    assert research_ok.json()["overall_stance"] != "insufficient_data"

    # Strict PIT before ingestion still returns empty (no future leakage)
    scan_pit = client.post(
        "/api/v1/market-data/screening/scan",
        json={"trade_date": trade_date.isoformat(), "asof": pit_early_asof, "limit": 20},
    )
    assert scan_pit.status_code == 200
    assert scan_pit.json()["matched_count"] == 0

    fin_pit = client.get(
        "/api/v1/market-data/fundamentals/analysis/asof",
        params={"instrument_id": "600519.SH", "asof": pit_early_asof},
    )
    assert fin_pit.status_code == 200
    assert fin_pit.json()["report_count"] == 0

    # Backtest requesting missing BJ calendar still fails closed with 409
    bt_bj = client.post(
        "/api/v1/backtests/technical-momentum",
        json={
            "start_date": "2026-10-01",
            "end_date": trade_date.isoformat(),
            "data_asof": late_asof,
            "initial_cash": "1000000",
            "benchmark_index_id": "000300.SH",
            "exchanges": ["SH", "SZ", "BJ"],
        },
    )
    assert bt_bj.status_code == 409, bt_bj.text


def test_fundamentals_optional_source_rejects_ambiguous_multi_source(tmp_path: Path) -> None:
    settings, _trade_date, source_asof = _seed_late_ingest_db(tmp_path)
    connection = initialize_database(settings)
    try:
        ingest_financial_reports(
            connection,
            [
                FinancialReport(
                    instrument_id="600519.SH",
                    statement_type="income",
                    period_end=date(2026, 9, 30),
                    period_basis="ytd",
                    announcement_at=datetime(2026, 10, 25, 0, 0, tzinfo=UTC),
                    currency="CNY",
                    metrics={"revenue": "120000000000"},
                    source_asof=source_asof,
                ),
            ],
            source="second_vendor",
            batch_id="fin-2",
        )
        connection.execute(
            "UPDATE financial_report_versions SET ingested_at = ?",
            [source_asof.replace(tzinfo=None)],
        )
    finally:
        connection.close()

    client = TestClient(create_app(settings))
    resp = client.get(
        "/api/v1/market-data/fundamentals/analysis/asof"
        "?instrument_id=600519.SH&asof=2026-12-20T23:59:00Z"
    )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert "baostock" in detail and "second_vendor" in detail
