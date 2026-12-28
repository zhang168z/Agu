from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from agu.config import Settings
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database
from agu.universe import resolve_point_in_time_universe


def make_connection(tmp_path: Path):
    return initialize_database(
        Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    )


def test_event_date_universe_excludes_future_ingestion_and_unknown_history(tmp_path):
    connection = make_connection(tmp_path)
    trade_date = date(2026, 12, 18)
    available_at = datetime(2026, 12, 18, 6, 30, tzinfo=UTC)
    cutoff = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    future_ingested_at = datetime(2026, 12, 18, 7, 30, tzinfo=UTC)

    instruments = [
        Instrument(
            "600000.SH", "600000", "SH", "Alpha", "stock", "active",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2010, 1, 1),
        ),
        Instrument(
            "600001.SH", "600001", "SH", "Not Yet Listed", "stock", "active",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2026, 12, 19),
        ),
        Instrument(
            "600002.SH", "600002", "SH", "Delisted", "stock", "delisted",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC),
            date(2010, 1, 1), date(2026, 12, 17),
        ),
        Instrument(
            "600003.SH", "600003", "SH", "Unknown Listing", "stock", "active",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC),
        ),
        Instrument(
            "600007.SH", "600007", "SH", "Inactive Without Delist Date",
            "stock", "inactive", datetime(2026, 12, 18, 6, 0, tzinfo=UTC),
        ),
        Instrument(
            "600004.SH", "600004", "SH", "Conflict A", "stock", "active",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2010, 1, 1),
        ),
        Instrument(
            "600005.SH", "600005", "SH", "Conflict B", "stock", "active",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2010, 1, 1),
        ),
        Instrument(
            "600006.SH", "600006", "SH", "No Classification", "stock", "active",
            datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2010, 1, 1),
        ),
    ]
    try:
        import_instruments(
            connection, instruments, source="master-a", batch_id="master-base"
        )
        import_instruments(
            connection,
            [
                Instrument(
                    "600004.SH", "600004", "SH", "Conflict A2", "stock", "active",
                    datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2010, 1, 1),
                )
            ],
            source="master-b",
            batch_id="master-conflict",
        )
        calendar = TradingSession(
            "SH", trade_date, True, date(2026, 12, 17), available_at
        )
        import_trading_calendar(
            connection, [calendar], source="calendar-a", batch_id="calendar-base"
        )

        classifications = [
            InstrumentClassification(
                "600000.SH", "SH", "MAIN", "NORMAL",
                date(2020, 1, 1), available_at, date(2010, 1, 1),
            ),
            InstrumentClassification(
                "600003.SH", "SH", "MAIN", "NORMAL",
                date(2020, 1, 1), available_at,
            ),
            InstrumentClassification(
                "600005.SH", "SH", "MAIN", "NORMAL",
                date(2020, 1, 1), available_at, date(2010, 1, 1),
            ),
        ]
        import_instrument_classifications(
            connection,
            classifications,
            source="classification-a",
            batch_id="classifications-base",
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    "600005.SH", "SH", "GROWTH", "NORMAL",
                    date(2020, 1, 1), available_at, date(2010, 1, 1),
                )
            ],
            source="classification-b",
            batch_id="classification-conflict",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = ?",
            [available_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = ?",
            [available_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = ?",
            [available_at.replace(tzinfo=None)],
        )

        future_asof = datetime(2026, 12, 18, 6, 45, tzinfo=UTC)
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH", "600000", "SH", "Alpha Future", "stock", "active",
                    future_asof, date(2010, 1, 1),
                )
            ],
            source="master-a",
            batch_id="master-future",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH", trade_date, False, date(2026, 12, 17), future_asof
                )
            ],
            source="calendar-a",
            batch_id="calendar-future",
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    "600000.SH", "SH", "STAR", "NORMAL",
                    date(2020, 1, 1), future_asof, date(2010, 1, 1),
                )
            ],
            source="classification-a",
            batch_id="classification-future",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = ? "
            "WHERE source_asof = ?",
            [future_ingested_at.replace(tzinfo=None), future_asof.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = ? "
            "WHERE source_asof = ?",
            [future_ingested_at.replace(tzinfo=None), future_asof.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = ? "
            "WHERE source_asof = ?",
            [future_ingested_at.replace(tzinfo=None), future_asof.replace(tzinfo=None)],
        )

        result = resolve_point_in_time_universe(
            connection, trade_date=trade_date, asof=cutoff
        )

        assert [item.instrument_id for item in result.members] == ["600000.SH"]
        assert result.members[0].name == "Alpha"
        assert result.members[0].board == "MAIN"
        assert result.master_snapshot_count == 8
        assert result.ambiguous_master_count == 1
        assert result.delisted_count == 1
        assert result.inactive_status_count == 1
        assert result.not_yet_listed_count == 1
        assert result.unknown_listing_date_count == 1
        assert result.listing_date_conflict_count == 0
        assert result.unclassified_count == 2
        assert result.ambiguous_classification_count == 1
        assert result.classification_coverage_pct == 33.3333
    finally:
        connection.close()


def test_universe_requires_asof_not_after_trade_date(tmp_path):
    connection = make_connection(tmp_path)
    try:
        try:
            resolve_point_in_time_universe(
                connection,
                trade_date=date(2026, 12, 18),
                asof=datetime(2026, 12, 19, 0, tzinfo=UTC),
            )
        except ValueError as exc:
            assert "on or before trade_date" in str(exc)
        else:
            raise AssertionError("future asof must be rejected")
    finally:
        connection.close()



def test_universe_allows_explicit_next_session_preopen_cutoff_and_rejects_late_cutoff():
    trade_date = date(2026, 12, 18)
    decision_session = date(2026, 12, 21)
    allowed_cutoff = datetime(2026, 12, 21, 1, tzinfo=UTC)

    class QueryReached(Exception):
        pass

    class FakeConnection:
        def execute(self, *args):
            raise QueryReached

    with pytest.raises(QueryReached):
        resolve_point_in_time_universe(
            FakeConnection(),
            trade_date=trade_date,
            asof=allowed_cutoff,
            decision_session=decision_session,
        )

    with pytest.raises(ValueError, match="no later than 09:00 Asia/Shanghai"):
        resolve_point_in_time_universe(
            object(),
            trade_date=trade_date,
            asof=datetime(2026, 12, 21, 2, tzinfo=UTC),
            decision_session=decision_session,
        )


def test_allow_late_snapshot_preserves_version_cutoffs(tmp_path):
    connection = make_connection(tmp_path)
    trade_date = date(2026, 12, 18)
    known_at = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    asof = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    too_late_at = datetime(2026, 12, 20, 13, 0, tzinfo=UTC)

    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH", "600000", "SH", "Visible", "stock", "active",
                    known_at, date(2010, 1, 1),
                ),
                Instrument(
                    "600001.SH", "600001", "SH", "Ingested Too Late", "stock", "active",
                    known_at, date(2010, 1, 1),
                ),
            ],
            source="master-a",
            batch_id="master-late",
        )
        import_trading_calendar(
            connection,
            [TradingSession("SH", trade_date, True, date(2026, 12, 17), known_at)],
            source="calendar-a",
            batch_id="calendar-late",
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    "600000.SH", "SH", "MAIN", "NORMAL",
                    date(2020, 1, 1), known_at, date(2010, 1, 1),
                ),
                InstrumentClassification(
                    "600001.SH", "SH", "MAIN", "NORMAL",
                    date(2020, 1, 1), known_at, date(2010, 1, 1),
                ),
            ],
            source="classification-a",
            batch_id="cls-late",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = ?",
            [known_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = ? "
            "WHERE instrument_id = '600001.SH'",
            [too_late_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = ?",
            [known_at.replace(tzinfo=None)],
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = ?",
            [known_at.replace(tzinfo=None)],
        )

        with pytest.raises(ValueError, match="asof must be on or before trade_date"):
            resolve_point_in_time_universe(
                connection,
                trade_date=trade_date,
                asof=asof,
            )

        result = resolve_point_in_time_universe(
            connection,
            trade_date=trade_date,
            asof=asof,
            allow_late_snapshot=True,
        )
        assert [item.instrument_id for item in result.members] == ["600000.SH"]
    finally:
        connection.close()
