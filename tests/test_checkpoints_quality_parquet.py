from datetime import date
from pathlib import Path

from agu.checkpoints import get_checkpoint, save_checkpoint
from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.parquet_store import archive_daily_bars, query_daily_bar_archive
from agu.quality import daily_bar_quality_report
from agu.storage import initialize_database


def make_db(tmp_path: Path):
    return initialize_database(Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1))


def test_checkpoint_round_trip_and_scope_isolation(tmp_path):
    db = make_db(tmp_path)
    try:
        assert get_checkpoint(db, "provider-x", "daily_bars") is None
        save_checkpoint(db, "provider-x", "daily_bars", "20261216")
        save_checkpoint(db, "provider-x", "daily_bars", "600000.SH", scope_key="600000.SH")
        assert get_checkpoint(db, "provider-x", "daily_bars") == "20261216"
        assert get_checkpoint(db, "provider-x", "daily_bars", "600000.SH") == "600000.SH"
    finally:
        db.close()


def test_quality_and_parquet_archive_round_trip(tmp_path):
    db = make_db(tmp_path)
    try:
        rows = [
            DailyBar("600000.SH", date(2026, 12, 16), "10", "11", "9", "10.5", 1000,
                     "10500", "2026-12-17T08:00:00+00:00"),
            DailyBar("600000.SH", date(2026, 12, 17), "10.5", "12", "10", "11.5", 1200,
                     "13800", "2026-12-18T08:00:00+00:00"),
        ]
        ingest_daily_bars(db, rows, source="fixture", batch_id="bars")
        report = daily_bar_quality_report(db)
        assert report.passed
        assert report.row_count == 2
        archive = tmp_path / "archive" / "daily_bars.parquet"
        assert archive_daily_bars(db, archive, start_date=date(2026, 12, 16),
                                  end_date=date(2026, 12, 17)) == 2
        result = query_daily_bar_archive(db, archive, instrument_id="600000.SH", limit=1)
        assert len(result) == 1
        assert result[0][1] == date(2026, 12, 17)
    finally:
        db.close()
