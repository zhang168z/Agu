from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from agu.config import Settings
from agu.financial_reports import query_financial_reports_asof
from agu.free_data_importers import (
    board_effective_start_date,
    classify_board_and_status,
    normalize_baostock_quarter_records,
    seed_price_limit_rules_and_classifications,
    sync_akshare_sectors,
    sync_baostock_financials,
    to_baostock_code,
)
from agu.fundamental_analysis import build_fundamental_snapshot
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.market_limit_analysis import calculate_market_limit_report
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.sector_rotation import calculate_sector_rotation
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_board_status_and_baostock_code_helpers() -> None:
    assert classify_board_and_status("600519.SH", "SH", "贵州茅台") == ("MAIN", "NORMAL")
    assert classify_board_and_status("688981.SH", "SH", "中芯国际") == ("STAR", "NORMAL")
    assert classify_board_and_status("300750.SZ", "SZ", "宁德时代") == ("CHINEXT", "NORMAL")
    assert classify_board_and_status("920566.BJ", "BJ", "梓橦宫") == ("BSE", "NORMAL")
    assert classify_board_and_status("000001.SZ", "SZ", "*ST示例") == ("MAIN", "*ST")
    assert classify_board_and_status("600001.SH", "SH", "ST示例") == ("MAIN", "ST")
    assert to_baostock_code("600519.SH") == "sh.600519"
    assert to_baostock_code("300750.SZ") == "sz.300750"
    assert to_baostock_code("920566.BJ") is None


def test_seed_rules_and_classifications_enables_limit_report(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    try:
        sessions = [date(2026, 12, d) for d in (18, 19, 20, 21, 22, 23, 24, 25)]
        import_instruments(
            db,
            [
                Instrument("600519.SH", "600519", "SH", "贵州茅台", "stock", "active",
                           asof, date(2026, 12, 18)),
            ],
            source="fqgate",
            batch_id="inst1",
        )
        import_trading_calendar(
            db,
            [
                TradingSession(
                    "SH",
                    s_date,
                    True,
                    sessions[i - 1] if i > 0 else None,
                    asof,
                )
                for i, s_date in enumerate(sessions)
            ],
            source="fqgate",
            batch_id="cal1",
        )
        ingest_daily_bars(
            db,
            [
                DailyBar("600519.SH", date(2026, 12, 24), Decimal("100"), Decimal("100"),
                         Decimal("100"), Decimal("100"), 1000, Decimal("100000"), asof),
                DailyBar("600519.SH", date(2026, 12, 25), Decimal("110"), Decimal("110"),
                         Decimal("110"), Decimal("110"), 1000, Decimal("110000"), asof),
            ],
            source="fqgate",
            batch_id="bars1",
        )
        res = seed_price_limit_rules_and_classifications(
            db, settings, effective_from=date(2026, 12, 20), batch_id_prefix="seed1"
        )
        assert res["rules_imported"] == 20
        assert res["classifications_imported"] == 1
        assert res["historical_board_classifications_imported"] == 1
        assert res["historical_board_source"] == "inferred_code_rule"
        assert Path(str(res["rules_archive"])).is_file()

        report = calculate_market_limit_report(
            db, date(2026, 12, 25), asof=datetime.now(UTC) + timedelta(minutes=1)
        )
        assert report.classified_count == 1
        assert report.summary.one_word_limit_up_count == 1

        # Verify historical board backfill keeps limit classification available before capture_date
        assert board_effective_start_date("SH", "STAR", None) == date(2019, 7, 22)
        assert board_effective_start_date("SZ", "CHINEXT", None) == date(2020, 8, 24)
        assert board_effective_start_date("BJ", "BSE", None) == date(2021, 11, 15)
        assert board_effective_start_date("SH", "MAIN", date(2025, 1, 2)) == date(2025, 1, 2)
    finally:
        db.close()


def test_baostock_financial_import_drops_missing_pubdate(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    now_utc = datetime.now(UTC)
    try:
        profit = [
            {
                "pubDate": "2026-04-25",
                "statDate": "2025-12-31",
                "MBRevenue": "150000000000",
                "netProfit": "70000000000",
                "epsTTM": "55.8",
                "roeAvg": "0.32",
                "gpMargin": "0.91",
                "npMargin": "0.52",
            },
            # Missing pubDate must be dropped
            {"pubDate": "", "statDate": "2025-09-30", "MBRevenue": "100"},
        ]
        balance = [
            {"pubDate": "2026-04-25", "statDate": "2025-12-31", "liabilityToAsset": "0.20"}
        ]
        cashflow = [
            {"pubDate": "2026-04-25", "statDate": "2025-12-31", "CFOToNP": "1.10"}
        ]
        recs, dropped = normalize_baostock_quarter_records(
            "600519.SH", profit, balance, cashflow, source_asof=now_utc
        )
        assert dropped == 1
        assert len(recs) == 3

        def fake_fetcher(inst_ids, years, quarters):
            return {"600519.SH": (profit, balance, cashflow)}, []

        res = sync_baostock_financials(
            db,
            settings,
            ["600519.SH", "920566.BJ"],
            years=(2025,),
            batch_id_prefix="bs1",
            fetcher=fake_fetcher,
        )
        assert res["reports_imported"] == 3
        assert res["dropped_missing_pubdate"] == 1
        assert res["skipped_unsupported"] == ["920566.BJ"]
        assert Path(str(res["archive_path"])).is_file()

        hist = query_financial_reports_asof(
            db,
            source="baostock",
            asof=now_utc + timedelta(minutes=1),
            instrument_id="600519.SH",
        )
        assert len(hist.items) == 3
        snap = build_fundamental_snapshot(
            list(hist.items),
            instrument_id="600519.SH",
            source="baostock",
            asof=now_utc + timedelta(minutes=1),
        )
        balance_item = next(item for item in hist.items if item.statement_type == "balance")
        assert balance_item.metrics["debt_to_asset_pct"] == Decimal("20")
        assert snap.report_count == 3
        assert snap.revenue_ttm == Decimal("150000000000")
    finally:
        db.close()


def test_akshare_sector_import_archives_and_powers_rotation(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    start = date(2026, 12, 1)
    try:
        def fake_fetcher(*, start_date, end_date, max_sectors, include_members):
            boards = [{"sector_name": "白酒", "board_code": "BK0896"}]
            bars = {
                "白酒": [
                    {
                        "日期": (start + timedelta(days=i)).isoformat(),
                        "开盘": 100 + i,
                        "最高": 102 + i,
                        "最低": 99 + i,
                        "收盘": 101 + i,
                        "成交量": 10000,
                        "成交额": 1000000,
                    }
                    for i in range(10)
                ]
            }
            members = {"白酒": ["600519.SH", "000858.SZ"]}
            return boards, bars, members, []

        res = sync_akshare_sectors(
            db,
            settings,
            start_date=start,
            end_date=start + timedelta(days=9),
            max_sectors=5,
            batch_id_prefix="ak1",
            fetcher=fake_fetcher,
        )
        assert res["sectors_imported"] == 1
        assert res["sector_bars_imported"] == 10
        assert res["memberships_imported"] == 2
        assert Path(res["archives"]["master"]).is_file()

        rot = calculate_sector_rotation(
            db,
            date.today(),
            asof=datetime.now(UTC) + timedelta(minutes=1),
            benchmark_index_id=None,
        )
        assert len(rot.items) == 1
        assert rot.items[0].sector_name == "白酒"
        assert rot.items[0].return_5d_pct is not None
    finally:
        db.close()
