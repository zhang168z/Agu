from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from agu.config import Settings
from agu.free_data_importers import (
    seed_price_limit_rules_and_classifications,
    sync_instrument_lifespans,
)
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database
from agu.universe import resolve_point_in_time_universe


def test_sync_instrument_lifespans_backfills_dates_and_enables_universe(tmp_path: Path) -> None:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    now = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    try:
        import_instruments(
            connection,
            [
                Instrument("600519.SH", "600519", "SH", "贵州茅台", "stock", "active", now, None),
                Instrument("000002.SZ", "000002", "SZ", "退市测试", "stock", "delisted", now, None),
                Instrument("920566.BJ", "920566", "BJ", "北交测试", "stock", "active", now, None),
                Instrument("600001.SH", "600001", "SH", "缺失日期", "stock", "active", now, None),
            ],
            source="master-init",
            batch_id="init-1",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession("SH", date(2026, 12, 18), True, date(2026, 12, 17), now),
                TradingSession("SZ", date(2026, 12, 18), True, date(2026, 12, 17), now),
                TradingSession("BJ", date(2026, 12, 18), True, date(2026, 12, 17), now),
            ],
            source="cal-init",
            batch_id="cal-1",
        )

        def fake_bs_fetcher():
            return [
                {
                    "code": "sh.600519",
                    "code_name": "贵州茅台",
                    "ipoDate": "2001-08-27",
                    "outDate": "",
                    "type": "1",
                    "status": "1",
                },
                {
                    "code": "sz.000002",
                    "code_name": "退市测试",
                    "ipoDate": "1991-01-29",
                    "outDate": "2026-12-01",
                    "type": "1",
                    "status": "0",
                },
                {
                    "code": "sh.600001",
                    "code_name": "缺失日期",
                    "ipoDate": "",
                    "outDate": "",
                    "type": "1",
                    "status": "1",
                },
            ]

        bj_called_with: list[str] = []

        def fake_bj_fetcher(ids):
            bj_called_with.extend(ids)
            return {"920566.BJ": date(2023, 5, 10)}

        summary = sync_instrument_lifespans(
            connection,
            settings,
            fetcher=fake_bs_fetcher,
            bj_fetcher=fake_bj_fetcher,
            batch_id_prefix="test-life",
        )

        assert summary["total_stocks"] == 4
        assert summary["updated_count"] == 3
        assert summary["with_list_date_count"] == 3
        assert summary["with_delist_date_count"] == 1
        assert summary["missing_list_date_count"] == 1
        assert bj_called_with == ["920566.BJ"]
        assert Path(str(summary["archive_path"])).is_file()

        rows = dict(
            connection.execute(
                "SELECT instrument_id, (list_date, delist_date) FROM instrument_master"
            ).fetchall()
        )
        assert rows["600519.SH"] == (date(2001, 8, 27), None)
        assert rows["000002.SZ"] == (date(1991, 1, 29), date(2026, 12, 1))
        assert rows["920566.BJ"] == (date(2023, 5, 10), None)
        assert rows["600001.SH"] == (None, None)

        seed_price_limit_rules_and_classifications(
            connection,
            settings,
            effective_from=date(2026, 12, 20),
            batch_id_prefix="test-rules",
        )

        universe = resolve_point_in_time_universe(
            connection,
            trade_date=date(2026, 12, 18),
            asof=datetime.now(UTC) + timedelta(minutes=1),
            allow_late_snapshot=True,
        )
        assert universe.eligible_count > 0
        assert "600519.SH" in {m.instrument_id for m in universe.members}
        assert "920566.BJ" in {m.instrument_id for m in universe.members}
        assert universe.unknown_listing_date_count == 1
    finally:
        connection.close()
