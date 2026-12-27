from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from agu.config import Settings
from agu.reference_data import Instrument, import_instruments
from agu.storage import initialize_database


def test_bulk_import_handles_special_chars_nulls_and_scale(tmp_path: Path) -> None:
    db = initialize_database(Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1))
    t0 = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    try:
        rows = [
            Instrument(
                instrument_id=f"{i:06d}.SH",
                symbol=f"{i:06d}",
                exchange="SH",
                name=r'股票"A,\N' + f"-{i}",
                instrument_type="stock",
                status="active",
                source_asof=t0,
                list_date=None if i % 2 == 0 else date(2020, 1, 2),
                delist_date=None,
            )
            for i in range(2_500)
        ]
        started = time.perf_counter()
        result = import_instruments(db, rows, source="fqgate", batch_id="bulk-1")
        elapsed = time.perf_counter() - started

        assert result.rows_processed == 2_500
        assert elapsed < 5.0
        assert db.execute("SELECT COUNT(*) FROM instrument_master").fetchone()[0] == 2_500
        assert db.execute("SELECT COUNT(*) FROM instrument_master_versions").fetchone()[0] == 2_500

        even_row = db.execute(
            "SELECT name, list_date FROM instrument_master WHERE instrument_id = '000000.SH'"
        ).fetchone()
        assert even_row == (r'股票"A,\N-0', None)
        odd_row = db.execute(
            "SELECT name, list_date FROM instrument_master WHERE instrument_id = '000001.SH'"
        ).fetchone()
        assert odd_row == (r'股票"A,\N-1', date(2020, 1, 2))

        # Newer revision updates canonical name and appends version row.
        import_instruments(
            db,
            [
                Instrument(
                    "000000.SH",
                    "000000",
                    "SH",
                    "改名股份",
                    "stock",
                    "active",
                    t1,
                    list_date=date(2019, 6, 1),
                )
            ],
            source="fqgate",
            batch_id="bulk-2",
        )
        assert db.execute(
            "SELECT name, list_date FROM instrument_master WHERE instrument_id = '000000.SH'"
        ).fetchone() == ("改名股份", date(2019, 6, 1))
        assert db.execute("SELECT COUNT(*) FROM instrument_master_versions").fetchone()[0] == 2_501
    finally:
        db.close()
