from datetime import UTC, date, datetime
from types import SimpleNamespace

import duckdb
import pytest

from agu.pattern_forward import evaluate_forward_returns


def versioned_connection():
    connection = duckdb.connect(":memory:")
    connection.execute(
        """
        CREATE TABLE daily_bar_versions (
            instrument_id VARCHAR,
            trade_date DATE,
            close DOUBLE,
            source_asof TIMESTAMP,
            ingested_at TIMESTAMP,
            payload_hash VARCHAR
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE market_review_versions (
            trade_date DATE,
            index_id VARCHAR,
            review_asof TIMESTAMP,
            created_at TIMESTAMP,
            payload_hash VARCHAR,
            report_json VARCHAR
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE trade_calendar_versions (
            exchange VARCHAR,
            trade_date DATE,
            is_open BOOLEAN,
            previous_trade_date DATE,
            source_asof TIMESTAMP,
            ingested_at TIMESTAMP,
            payload_hash VARCHAR
        )
        """
    )
    return connection


def insert_bar(connection, trade_date, close, *, source_asof, ingested_at, digest):
    connection.execute(
        "INSERT INTO daily_bar_versions VALUES (?, ?, ?, ?, ?, ?)",
        [
            "600000.SH",
            trade_date,
            close,
            source_asof,
            ingested_at,
            digest,
        ],
    )


def insert_session(
    connection,
    trade_date,
    is_open,
    previous_trade_date,
    *,
    source_asof,
    ingested_at,
    digest,
):
    connection.execute(
        "INSERT INTO trade_calendar_versions VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            "SH",
            trade_date,
            is_open,
            previous_trade_date,
            source_asof,
            ingested_at,
            digest,
        ],
    )


def test_forward_returns_use_only_point_in_time_versions_and_exchange_sessions():
    connection = versioned_connection()
    try:
        sessions = [
            date(2026, 1, 5),
            date(2026, 1, 6),
            date(2026, 1, 7),
            date(2026, 1, 8),
            date(2026, 1, 9),
        ]
        for index, session in enumerate(sessions):
            insert_session(
                connection,
                session,
                True,
                sessions[index - 1] if index else None,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"calendar-{index}",
            )
        for index, close in ((0, 10.0), (1, 11.0), (2, 12.0), (4, 15.0)):
            insert_bar(
                connection,
                sessions[index],
                close,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"bar-{index}",
            )

        # A later correction was not known at the query cutoff and must not leak.
        insert_bar(
            connection,
            sessions[1],
            99.0,
            source_asof=datetime(2026, 1, 20),
            ingested_at=datetime(2026, 1, 20),
            digest="future-bar-revision",
        )
        insert_bar(
            connection,
            sessions[1],
            77.0,
            source_asof=datetime(2026, 1, 1),
            ingested_at=datetime(2026, 1, 20),
            digest="late-ingested-bar-revision",
        )
        insert_session(
            connection,
            sessions[2],
            False,
            sessions[1],
            source_asof=datetime(2026, 1, 20),
            ingested_at=datetime(2026, 1, 20),
            digest="future-calendar-revision",
        )

        match = SimpleNamespace(
            instrument_id="600000.SH",
            exchange="SH",
            end_date=sessions[0],
            start_date=sessions[0],
            similarity_pct=90.0,
        )
        result = evaluate_forward_returns(
            connection,
            [match],
            asof=datetime(2026, 1, 15, tzinfo=UTC),
            horizons=(1, 2, 3, 4),
        )

        assert result.outcomes[0].returns_pct == {
            1: 10.0,
            2: 20.0,
            3: None,
            4: 50.0,
        }
        assert [item.observations for item in result.summaries] == [1, 1, 0, 1]
        assert result.summaries[2].mean_return_pct is None
        assert result.summaries[0].positive_rate_pct == 100.0
        assert any("source_asof and ingested_at" in item for item in result.limitations)
    finally:
        connection.close()


def test_forward_horizons_beyond_query_cutoff_are_unavailable():
    connection = versioned_connection()
    try:
        sessions = [date(2026, 1, day) for day in (5, 6, 7, 8)]
        for index, session in enumerate(sessions):
            insert_session(
                connection,
                session,
                True,
                sessions[index - 1] if index else None,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"calendar-{index}",
            )
            insert_bar(
                connection,
                session,
                10.0 + index,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"bar-{index}",
            )
        match = SimpleNamespace(
            instrument_id="600000.SH",
            exchange="SH",
            end_date=sessions[0],
            start_date=sessions[0],
            similarity_pct=90.0,
        )
        result = evaluate_forward_returns(
            connection,
            [match],
            asof=datetime(2026, 1, 7, 23, 59, tzinfo=UTC),
            horizons=(1, 2, 3),
        )
        assert result.outcomes[0].returns_pct == {
            1: 10.0,
            2: 20.0,
            3: None,
        }
    finally:
        connection.close()


def test_calendar_gap_makes_later_forward_horizons_unavailable():
    connection = versioned_connection()
    try:
        sessions = [
            date(2026, 1, 5),
            date(2026, 1, 6),
            date(2026, 1, 8),
            date(2026, 1, 9),
        ]
        previous_dates = [None, sessions[0], date(2026, 1, 7), sessions[2]]
        for index, session in enumerate(sessions):
            insert_session(
                connection,
                session,
                True,
                previous_dates[index],
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"calendar-{index}",
            )
            insert_bar(
                connection,
                session,
                10.0 + index,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"bar-{index}",
            )
        match = SimpleNamespace(
            instrument_id="600000.SH",
            exchange="SH",
            end_date=sessions[0],
            start_date=sessions[0],
            similarity_pct=90.0,
        )
        result = evaluate_forward_returns(
            connection,
            [match],
            asof=datetime(2026, 1, 15, tzinfo=UTC),
            horizons=(1, 2, 3),
        )
        assert result.outcomes[0].returns_pct == {
            1: 10.0,
            2: None,
            3: None,
        }
    finally:
        connection.close()


def test_conflicting_same_timestamp_bar_versions_are_excluded():
    connection = versioned_connection()
    try:
        sessions = [date(2026, 1, 5), date(2026, 1, 6)]
        for index, session in enumerate(sessions):
            insert_session(
                connection,
                session,
                True,
                sessions[index - 1] if index else None,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"calendar-{index}",
            )
        insert_bar(
            connection,
            sessions[0],
            10.0,
            source_asof=datetime(2026, 1, 1),
            ingested_at=datetime(2026, 1, 1),
            digest="event-bar",
        )
        for close, digest in ((11.0, "future-a"), (12.0, "future-b")):
            insert_bar(
                connection,
                sessions[1],
                close,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=digest,
            )
        match = SimpleNamespace(
            instrument_id="600000.SH",
            exchange="SH",
            end_date=sessions[0],
            start_date=sessions[0],
            similarity_pct=90.0,
        )
        result = evaluate_forward_returns(
            connection,
            [match],
            asof=datetime(2026, 1, 15, tzinfo=UTC),
            horizons=(1,),
        )
        assert result.outcomes[0].returns_pct == {1: None}
        assert result.summaries[0].observations == 0
    finally:
        connection.close()


def test_overlap_and_regime_breakdown_use_same_day_persisted_reviews():
    connection = versioned_connection()
    try:
        sessions = [date(2026, 1, day) for day in (5, 6, 7)]
        for index, session in enumerate(sessions):
            insert_session(
                connection,
                session,
                True,
                sessions[index - 1] if index else None,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"calendar-{index}",
            )
            insert_bar(
                connection,
                session,
                10.0 + index,
                source_asof=datetime(2026, 1, 1),
                ingested_at=datetime(2026, 1, 1),
                digest=f"bar-{index}",
            )

        report_strong = '{"regime":{"phase":"strong"}}'
        report_risk_off = '{"regime":{"phase":"risk_off"}}'
        report_hot = '{"regime":{"phase":"hot"}}'
        connection.executemany(
            "INSERT INTO market_review_versions VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    sessions[0],
                    "000001.SH",
                    datetime(2026, 1, 5, 8),
                    datetime(2026, 1, 5, 8, 5),
                    "review-strong",
                    report_strong,
                ),
                (
                    sessions[0],
                    "399001.SZ",
                    datetime(2026, 1, 5, 8),
                    datetime(2026, 1, 5, 8, 5),
                    "review-risk-off",
                    report_risk_off,
                ),
                (
                    sessions[0],
                    "000001.SH",
                    datetime(2026, 1, 6, 8),
                    datetime(2026, 1, 6, 8, 5),
                    "review-hot-after-event",
                    report_hot,
                ),
            ],
        )
        matches = [
            SimpleNamespace(
                instrument_id="600000.SH",
                exchange="SH",
                start_date=date(2025, 12, 15),
                end_date=sessions[0],
                similarity_pct=99.0,
            ),
            SimpleNamespace(
                instrument_id="600000.SH",
                exchange="SH",
                start_date=date(2025, 12, 16),
                end_date=sessions[0],
                similarity_pct=98.0,
            ),
            SimpleNamespace(
                instrument_id="600001.SH",
                exchange="SH",
                start_date=date(2025, 12, 15),
                end_date=sessions[0],
                similarity_pct=90.0,
            ),
        ]

        selected = evaluate_forward_returns(
            connection,
            matches,
            asof=datetime(2026, 1, 10, tzinfo=UTC),
            horizons=(1,),
            regime_index_id="000001.SH",
        )
        assert selected.non_overlapping_match_count == 2
        assert selected.overlap_excluded_count == 1
        assert selected.non_overlapping_summaries[0].observations == 1
        assert selected.regime_index_id == "000001.SH"
        assert selected.regime_classified_matches == 2
        assert selected.regime_unavailable_matches == 0
        assert selected.regime_coverage_pct == 100.0
        assert selected.regime_summaries[0].regime_phase == "strong"
        assert selected.regime_summaries[0].observations == 1

        ambiguous = evaluate_forward_returns(
            connection,
            matches,
            asof=datetime(2026, 1, 10, tzinfo=UTC),
            horizons=(1,),
        )
        assert ambiguous.regime_index_id is None
        assert ambiguous.regime_classified_matches == 0
        assert ambiguous.regime_unavailable_matches == 2
        assert ambiguous.regime_coverage_pct == 0.0
        assert ambiguous.regime_summaries[0].regime_phase == (
            "ambiguous_multiple_indices"
        )
    finally:
        connection.close()


def test_empty_matches_return_empty_summaries_without_database_reads():
    connection = duckdb.connect(":memory:")
    try:
        result = evaluate_forward_returns(
            connection,
            [],
            asof=datetime(2026, 1, 15, tzinfo=UTC),
            horizons=(5, 10),
        )
        assert result.outcomes == ()
        assert [item.observations for item in result.summaries] == [0, 0]
    finally:
        connection.close()


@pytest.mark.parametrize("horizons", [(), (0,), (251,), (5, 5), (True,)])
def test_forward_evaluation_rejects_invalid_horizons(horizons):
    connection = duckdb.connect(":memory:")
    try:
        with pytest.raises(ValueError):
            evaluate_forward_returns(
                connection,
                [],
                asof=datetime(2026, 1, 15, tzinfo=UTC),
                horizons=horizons,
            )
    finally:
        connection.close()


def test_forward_evaluation_requires_timezone_aware_cutoff():
    connection = duckdb.connect(":memory:")
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            evaluate_forward_returns(
                connection,
                [],
                asof=datetime(2026, 1, 15),
            )
    finally:
        connection.close()
