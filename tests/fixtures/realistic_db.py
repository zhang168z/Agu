"""Realistic 'dirty' DuckDB + SQLite fixture mirroring local F:\\AguData characteristics."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from agu.config import Settings
from agu.financial_reports import FinancialReport, ingest_financial_reports
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.meta_store import default_meta_db_path, open_meta_db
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


def seed_realistic_db(data_dir: Path) -> dict[str, object]:
    """Seed DuckDB + SQLite with sample-pool data mirroring real local conditions.

    Characteristics:
    - 400 master stocks total; 60 covered by daily bars (15% < 20% -> is_sample_pool=True).
    - 5 uncovered stocks have list_date=None (unknown_listing_date_count=5).
    - trade_calendar contains ONLY SH and SZ (no BJ).
    - Sector tables intentionally left empty (0 rows).
    - financial_report_versions has a single source ('baostock') for 600000.SH.
    - ingested_at is 3ms later than source_asof across all versioned tables.
    """
    settings = Settings(data_dir, "INFO", 1, "512MB", 1, 1)
    trade_date = date(2026, 12, 18)
    source_asof = datetime(2026, 12, 20, 13, 26, 34, 273000, tzinfo=UTC)
    ingested_at = datetime(2026, 12, 20, 13, 26, 34, 276000, tzinfo=UTC)
    sessions = _make_sessions(trade_date, 65)
    default_list_date = date(2015, 1, 5)

    connection = initialize_database(settings)
    meta_conn = open_meta_db(default_meta_db_path(settings.data_dir))
    try:
        instruments: list[Instrument] = []
        classifications: list[InstrumentClassification] = []
        covered_ids: list[str] = []

        # 30 SH covered stocks + 30 SZ covered stocks
        for i in range(30):
            sh_sym = f"{600000 + i:06d}"
            sh_id = f"{sh_sym}.SH"
            covered_ids.append(sh_id)
            instruments.append(
                Instrument(
                    sh_id, sh_sym, "SH", f"沪样本{i:02d}", "stock", "active",
                    source_asof, default_list_date,
                )
            )
            classifications.append(
                InstrumentClassification(
                    sh_id, "SH", "MAIN", "NORMAL",
                    default_list_date, source_asof, default_list_date,
                )
            )

            sz_sym = f"{1 + i:06d}"
            sz_id = f"{sz_sym}.SZ"
            covered_ids.append(sz_id)
            instruments.append(
                Instrument(
                    sz_id, sz_sym, "SZ", f"深样本{i:02d}", "stock", "active",
                    source_asof, default_list_date,
                )
            )
            classifications.append(
                InstrumentClassification(
                    sz_id, "SZ", "MAIN", "NORMAL",
                    default_list_date, source_asof, default_list_date,
                )
            )

        # 340 uncovered master stocks; last 5 have list_date=None
        for i in range(340):
            sym = f"{600100 + i:06d}"
            inst_id = f"{sym}.SH"
            list_d = None if i >= 335 else default_list_date
            cls_from = date(1996, 12, 16) if list_d is None else list_d
            instruments.append(
                Instrument(
                    inst_id, sym, "SH", f"未覆盖{i:03d}", "stock", "active",
                    source_asof, list_d,
                )
            )
            classifications.append(
                InstrumentClassification(
                    inst_id, "SH", "MAIN", "NORMAL",
                    cls_from, source_asof, list_d,
                )
            )

        import_instruments(connection, instruments, source="master-fixture", batch_id="m-fix")
        import_instrument_classifications(
            connection,
            classifications,
            source="inferred_code_rule",
            batch_id="cls-fix",
        )

        # Calendar: SH and SZ only (no BJ)
        cal_rows: list[TradingSession] = []
        for idx, d in enumerate(sessions):
            prev_d = sessions[idx - 1] if idx > 0 else None
            cal_rows.append(TradingSession("SH", d, True, prev_d, source_asof))
            cal_rows.append(TradingSession("SZ", d, True, prev_d, source_asof))
        import_trading_calendar(connection, cal_rows, source="cal-fixture", batch_id="c-fix")

        # Daily bars for 60 covered stocks with varying trends
        bars: list[DailyBar] = []
        for stock_idx, inst_id in enumerate(covered_ids):
            base = Decimal("20.00") + Decimal(stock_idx) * Decimal("1.50")
            drift = Decimal("0.15") if stock_idx % 2 == 0 else Decimal("-0.05")
            for day_idx, d in enumerate(sessions):
                wave = Decimal(((day_idx + stock_idx) % 5) - 2) * Decimal("0.08")
                raw_close = (base + drift * Decimal(day_idx) + wave).quantize(Decimal("0.01"))
                close = max(Decimal("1.00"), raw_close)
                volume = 1_500_000 + (stock_idx % 10) * 100_000 + day_idx * 5_000
                bars.append(
                    DailyBar(
                        instrument_id=inst_id,
                        trade_date=d,
                        open=(close - Decimal("0.10")).quantize(Decimal("0.01")),
                        high=(close + Decimal("0.25")).quantize(Decimal("0.01")),
                        low=max(
                            Decimal("0.50"),
                            (close - Decimal("0.20")).quantize(Decimal("0.01")),
                        ),
                        close=close,
                        volume=volume,
                        turnover=(close * Decimal(volume)).quantize(Decimal("0.01")),
                        source_asof=source_asof,
                    )
                )
        ingest_daily_bars(connection, bars, source="fqgate", batch_id="b-fix")

        # Index bars for the 4 core indices
        idx_bars: list[IndexBar] = []
        for idx_pos, index_id in enumerate(("000001.SH", "399001.SZ", "000300.SH", "399006.SZ")):
            base_idx = Decimal("3000.00") + Decimal(idx_pos) * Decimal("350.00")
            for day_idx, d in enumerate(sessions):
                close = (base_idx + Decimal(day_idx) * Decimal("2.50")).quantize(Decimal("0.01"))
                idx_bars.append(
                    IndexBar(
                        index_id=index_id,
                        trade_date=d,
                        open=(close - Decimal("5.00")).quantize(Decimal("0.01")),
                        high=(close + Decimal("8.00")).quantize(Decimal("0.01")),
                        low=(close - Decimal("7.00")).quantize(Decimal("0.01")),
                        close=close,
                        volume=100_000_000 + day_idx * 1_000_000,
                        turnover=Decimal("10000000000.00"),
                        source_asof=source_asof,
                    )
                )
        import_index_bars(connection, idx_bars, source="fqgate", batch_id="idx-fix")

        # Single financial source ('baostock') for 600000.SH
        ann_at = datetime(2026, 10, 25, 0, 0, tzinfo=UTC)
        ingest_financial_reports(
            connection,
            [
                FinancialReport(
                    instrument_id="600000.SH",
                    statement_type="income",
                    period_end=date(2026, 9, 30),
                    period_basis="ytd",
                    announcement_at=ann_at,
                    currency="CNY",
                    metrics={"revenue": "120000000000", "parent_net_profit": "40000000000"},
                    source_asof=source_asof,
                ),
                FinancialReport(
                    instrument_id="600000.SH",
                    statement_type="balance",
                    period_end=date(2026, 9, 30),
                    period_basis="quarter",
                    announcement_at=ann_at,
                    currency="CNY",
                    metrics={
                        "total_assets": "900000000000",
                        "total_liabilities": "450000000000",
                        "parent_equity": "450000000000",
                    },
                    source_asof=source_asof,
                ),
                FinancialReport(
                    instrument_id="600000.SH",
                    statement_type="cashflow",
                    period_end=date(2026, 9, 30),
                    period_basis="ytd",
                    announcement_at=ann_at,
                    currency="CNY",
                    metrics={"operating_cash_flow": "50000000000"},
                    source_asof=source_asof,
                ),
            ],
            source="baostock",
            batch_id="fin-fix",
        )

        # Simulate ingested_at 3ms later than source_asof across all versioned tables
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
        meta_conn.close()
        connection.close()

    return {
        "settings": settings,
        "trade_date": trade_date,
        "sample_instrument": "600000.SH",
        "source_asof": source_asof,
    }
