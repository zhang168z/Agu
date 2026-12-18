from datetime import UTC, date, datetime

import pytest

from agu.reference_data import (
    InstrumentClassification,
    import_instrument_classifications,
)


def test_instrument_classification_import_preserves_source_versions(tmp_path):
    from agu.config import Settings
    from agu.storage import initialize_database

    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    try:
        versions = [
            InstrumentClassification(
                "000001.SZ", "SZ", "MAIN", "NORMAL", date(2020, 1, 1),
                datetime(2026, 12, 16, 8, tzinfo=UTC), listing_date=date(1991, 4, 3),
            ),
            InstrumentClassification(
                "000001.SZ", "SZ", "MAIN", "ST", date(2026, 12, 17),
                datetime(2026, 12, 17, 8, tzinfo=UTC), listing_date=date(1991, 4, 3),
            ),
        ]
        result = import_instrument_classifications(
            connection, versions, source="fixture", batch_id="class-v1", batch_size=1
        )
        assert result.rows_processed == 2
        import_instrument_classifications(
            connection, versions, source="fixture", batch_id="class-v2", batch_size=2
        )
        assert connection.execute(
            "SELECT COUNT(*) FROM instrument_classifications"
        ).fetchone()[0] == 2
    finally:
        connection.close()


def test_instrument_classification_requires_aware_source_timestamp(tmp_path):
    from agu.config import Settings
    from agu.storage import initialize_database

    connection = initialize_database(Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1))
    try:
        row = InstrumentClassification(
            "000001.SZ", "SZ", "MAIN", "NORMAL", date(2020, 1, 1),
            datetime(2026, 12, 16, 8), listing_date=date(1991, 4, 3),
        )
        with pytest.raises(ValueError, match="timezone-aware"):
            import_instrument_classifications(
                connection, [row], source="fixture", batch_id="bad-class"
            )
    finally:
        connection.close()
