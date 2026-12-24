from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from agu.config import Settings
from agu.reference_data import (
    AdjustmentFactor,
    Instrument,
    TradingSession,
    import_adjustment_factors,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def connection(tmp_path: Path):
    return initialize_database(Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1))


def test_reference_imports_are_idempotent_and_version_aware(tmp_path):
    db = connection(tmp_path)
    try:
        newer = Instrument(
            "600000.SH", "600000", "SH", "浦发银行", "stock", "active",
            datetime(2026, 12, 17, tzinfo=UTC),
        )
        older = Instrument(
            "600000.SH", "600000", "SH", "旧名称", "stock", "active",
            datetime(2026, 12, 16, tzinfo=UTC),
        )
        import_instruments(db, [newer], source="fixture", batch_id="i1", batch_size=1)
        import_instruments(db, [older], source="fixture", batch_id="i2", batch_size=1)
        assert db.execute("SELECT name FROM instrument_master").fetchone()[0] == "浦发银行"
        assert db.execute(
            "SELECT COUNT(*) FROM instrument_master_versions"
        ).fetchone()[0] == 2
        import_trading_calendar(
            db,
            [TradingSession("SSE", date(2026, 12, 17), True)],
            source="fixture",
            batch_id="c1",
        )
        import_adjustment_factors(
            db,
            [AdjustmentFactor("600000.SH", date(2026, 12, 17), "1.25",
                              datetime(2026, 12, 17, 16, tzinfo=UTC))],
            source="fixture",
            batch_id="a1",
        )
        assert db.execute(
            "SELECT COUNT(*) FROM trade_calendar"
        ).fetchone()[0] == 1
        factor = db.execute("SELECT adj_factor FROM adjustment_factors").fetchone()[0]
        assert str(factor) == "1.250000000000"
        assert db.execute(
            "SELECT COUNT(*) FROM adjustment_factor_versions"
        ).fetchone()[0] == 1
    finally:
        db.close()


def test_invalid_adjustment_factor_rolls_back_and_records_failure(tmp_path):
    db = connection(tmp_path)
    try:
        with pytest.raises(ValueError, match="greater than zero"):
            import_adjustment_factors(
                db,
                [AdjustmentFactor("600000.SH", date(2026, 12, 17), 0)],
                source="fixture",
                batch_id="bad",
            )
        status = db.execute(
            "SELECT status FROM data_batches WHERE batch_id='bad'"
        ).fetchone()[0]
        assert status == "failed"
    finally:
        db.close()


def test_cross_chunk_duplicate_reference_key_is_upserted(tmp_path):
    db = connection(tmp_path)
    try:
        rows = [
            TradingSession("SSE", date(2026, 12, 17), False),
            TradingSession("SSE", date(2026, 12, 17), True),
        ]
        import_trading_calendar(
            db, rows, source="fixture", batch_id="calendar", batch_size=1
        )
        assert db.execute(
            "SELECT COUNT(*) FROM trade_calendar"
        ).fetchone()[0] == 1
        assert db.execute(
            "SELECT is_open FROM trade_calendar"
        ).fetchone()[0] is True
        assert db.execute(
            "SELECT COUNT(*) FROM trade_calendar_versions"
        ).fetchone()[0] == 0
    finally:
        db.close()


def test_instrument_without_source_timestamp_is_not_added_to_pit_history(tmp_path):
    db = connection(tmp_path)
    try:
        import_instruments(
            db,
            [Instrument("600001.SH", "600001", "SH", "Peer", "stock", "active")],
            source="fixture",
            batch_id="unversioned-instrument",
        )
        assert db.execute("SELECT COUNT(*) FROM instrument_master").fetchone()[0] == 1
        assert db.execute(
            "SELECT COUNT(*) FROM instrument_master_versions"
        ).fetchone()[0] == 0
    finally:
        db.close()


def test_trading_calendar_versions_are_immutable_and_stale_updates_do_not_overwrite(
    tmp_path,
):
    db = connection(tmp_path)
    trade_date = date(2026, 12, 18)
    older = TradingSession(
        "SSE", trade_date, True, None,
        datetime(2026, 12, 17, 8, tzinfo=UTC),
    )
    newer = TradingSession(
        "SSE", trade_date, False, None,
        datetime(2026, 12, 18, 8, tzinfo=UTC),
    )
    try:
        import_trading_calendar(
            db, [older], source="exchange", batch_id="calendar-old"
        )
        import_trading_calendar(
            db, [newer], source="exchange", batch_id="calendar-new"
        )
        import_trading_calendar(
            db, [older], source="exchange", batch_id="calendar-stale"
        )
        assert db.execute(
            "SELECT is_open FROM trade_calendar WHERE exchange='SSE'"
        ).fetchone()[0] is False
        assert db.execute(
            "SELECT COUNT(*) FROM trade_calendar_versions"
        ).fetchone()[0] == 2
    finally:
        db.close()


def test_naive_trading_calendar_source_timestamp_is_rejected(tmp_path):
    db = connection(tmp_path)
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            import_trading_calendar(
                db,
                [TradingSession(
                    "SSE", date(2026, 12, 18), True, None,
                    datetime(2026, 12, 17, 8),
                )],
                source="fixture",
                batch_id="calendar-naive",
            )
    finally:
        db.close()



def test_adjustment_factor_revisions_are_append_only_and_stale_safe(tmp_path):
    db = connection(tmp_path)
    trade_date = date(2026, 12, 17)
    old = AdjustmentFactor(
        "600000.SH", trade_date, "1.25", datetime(2026, 12, 17, 8, tzinfo=UTC)
    )
    new = AdjustmentFactor(
        "600000.SH", trade_date, "1.30", datetime(2026, 12, 18, 8, tzinfo=UTC)
    )
    try:
        import_adjustment_factors(
            db, [old], source="fixture", batch_id="factor-old"
        )
        import_adjustment_factors(
            db, [new], source="fixture", batch_id="factor-new"
        )
        import_adjustment_factors(
            db, [old], source="fixture", batch_id="factor-stale"
        )
        assert str(db.execute(
            "SELECT adj_factor FROM adjustment_factors"
        ).fetchone()[0]) == "1.300000000000"
        assert db.execute(
            "SELECT COUNT(*) FROM adjustment_factor_versions"
        ).fetchone()[0] == 2
    finally:
        db.close()
