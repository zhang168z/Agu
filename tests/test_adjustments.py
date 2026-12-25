from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from agu.adjustments import load_adjustment_factor_history
from agu.config import Settings
from agu.reference_data import AdjustmentFactor, import_adjustment_factors
from agu.storage import initialize_database


def test_adjustment_factor_history_obeys_both_time_cutoffs_and_source(tmp_path):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    trade_date = date(2026, 12, 18)
    published_at = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    try:
        import_adjustment_factors(
            connection,
            [AdjustmentFactor("600000.SH", trade_date, "1.25", published_at)],
            source="provider-a",
            batch_id="factor-a",
        )
        import_adjustment_factors(
            connection,
            [AdjustmentFactor("600000.SH", trade_date, "9.99", published_at)],
            source="provider-b",
            batch_id="factor-b",
        )

        before_ingestion = published_at + timedelta(minutes=1)
        assert load_adjustment_factor_history(
            connection,
            ["600000.SH"],
            start_date=trade_date,
            end_date=trade_date,
            source="provider-a",
            asof=before_ingestion,
        ) == ()

        visible = load_adjustment_factor_history(
            connection,
            ["600000.SH"],
            start_date=trade_date,
            end_date=trade_date,
            source="provider-a",
            asof=datetime.now(UTC) + timedelta(days=1),
        )
        assert len(visible) == 1
        assert visible[0].adj_factor == Decimal("1.250000000000")
        assert visible[0].source == "provider-a"
        assert visible[0].source_asof == published_at
    finally:
        connection.close()


def test_adjustment_factor_history_fails_on_conflicting_latest_payloads(tmp_path):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    trade_date = date(2026, 12, 18)
    published_at = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    try:
        import_adjustment_factors(
            connection,
            [AdjustmentFactor("600000.SH", trade_date, "1.25", published_at)],
            source="provider-a",
            batch_id="factor-a",
        )
        original = connection.execute(
            """
            SELECT ingested_at FROM adjustment_factor_versions
            WHERE instrument_id='600000.SH' AND trade_date=?
            """,
            [trade_date],
        ).fetchone()[0]
        connection.execute(
            """
            INSERT INTO adjustment_factor_versions
            (instrument_id, trade_date, adj_factor, source, source_asof,
             payload_hash, ingested_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                "600000.SH",
                trade_date,
                Decimal("1.30"),
                "provider-a",
                published_at.replace(tzinfo=None),
                "f" * 64,
                original,
            ],
        )

        with pytest.raises(LookupError, match="ambiguous latest"):
            load_adjustment_factor_history(
                connection,
                ["600000.SH"],
                start_date=trade_date,
                end_date=trade_date,
                source="provider-a",
                asof=datetime.now(UTC) + timedelta(days=1),
            )
    finally:
        connection.close()


def test_adjustment_factor_history_validates_request_bounds(tmp_path):
    connection = initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            load_adjustment_factor_history(
                connection,
                ["600000.SH"],
                start_date=date(2026, 12, 18),
                end_date=date(2026, 12, 18),
                source="provider-a",
                asof=datetime(2026, 12, 25),
            )
        with pytest.raises(ValueError, match="must not be after"):
            load_adjustment_factor_history(
                connection,
                ["600000.SH"],
                start_date=date(2026, 12, 19),
                end_date=date(2026, 12, 18),
                source="provider-a",
                asof=datetime.now(UTC),
            )
    finally:
        connection.close()
