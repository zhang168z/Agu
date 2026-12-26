from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from agu.backtest import BacktestConfig, run_backtest
from agu.backtest_data import load_benchmark_closes, load_execution_market_data
from agu.config import Settings
from agu.execution import ExecutionCostConfig
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.price_limits import LimitState, PriceLimitRule, persist_price_limit_rules
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def test_execution_data_uses_versioned_bars_rules_and_previous_close(tmp_path):
    settings = Settings(
        tmp_path / "market",
        "INFO",
        1,
        "512MB",
        1,
        1,
    )
    connection = initialize_database(settings)
    instrument_id = "600000.SH"
    first_session = date(2026, 12, 18)
    second_session = date(2026, 12, 21)
    previous_session = date(2026, 12, 17)
    base_asof = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
    calendar_asof = datetime(2026, 12, 16, 8, 0, tzinfo=UTC)
    first_bar_asof = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    second_bar_asof = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
    later_source_asof = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    dataset_cutoff = datetime(2026, 12, 22, 23, 0, tzinfo=UTC)
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    instrument_id,
                    "600000",
                    "SH",
                    "Alpha",
                    "stock",
                    "active",
                    base_asof,
                    date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="master",
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    instrument_id,
                    "SH",
                    "MAIN",
                    "NORMAL",
                    date(2020, 1, 1),
                    base_asof,
                    date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="classification",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    previous_session,
                    True,
                    date(2026, 12, 16),
                    calendar_asof,
                ),
                TradingSession(
                    "SH",
                    first_session,
                    True,
                    previous_session,
                    calendar_asof,
                ),
                TradingSession(
                    "SH",
                    second_session,
                    True,
                    first_session,
                    calendar_asof,
                ),
            ],
            source="fixture",
            batch_id="calendar",
        )
        persist_price_limit_rules(
            connection,
            [
                PriceLimitRule(
                    "SH",
                    "MAIN",
                    "NORMAL",
                    date(2010, 1, 1),
                    None,
                    Decimal("0.10"),
                    0,
                    Decimal("0.01"),
                    "fixture",
                    base_asof,
                )
            ],
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE price_limit_rules SET ingested_at = source_asof"
        )
        ingest_daily_bars(
            connection,
            [
                DailyBar(
                    instrument_id,
                    previous_session,
                    "9.90",
                    "10.10",
                    "9.80",
                    "10.00",
                    100_000,
                    source_asof=base_asof,
                ),
                DailyBar(
                    instrument_id,
                    first_session,
                    "10.00",
                    "11.00",
                    "10.00",
                    "11.00",
                    200_000,
                    source_asof=first_bar_asof,
                ),
                DailyBar(
                    instrument_id,
                    second_session,
                    "11.00",
                    "11.50",
                    "10.90",
                    "11.20",
                    150_000,
                    source_asof=second_bar_asof,
                ),
            ],
            source="fixture",
            batch_id="bars-base",
        )
        connection.execute(
            "UPDATE daily_bar_versions SET ingested_at = source_asof"
        )
        import_instruments(
            connection,
            [
                Instrument(
                    instrument_id,
                    "600000",
                    "SH",
                    "Alpha delisted",
                    "stock",
                    "delisted",
                    later_source_asof,
                    date(2010, 1, 1),
                    second_session,
                )
            ],
            source="fixture",
            batch_id="master-late-revision",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = ? WHERE source_asof = ?",
            [
                later_source_asof.replace(tzinfo=None),
                later_source_asof.replace(tzinfo=None),
            ],
        )
        import_instrument_classifications(
            connection,
            [
                InstrumentClassification(
                    instrument_id,
                    "SH",
                    "GROWTH",
                    "NORMAL",
                    date(2020, 1, 1),
                    later_source_asof,
                    date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="classification-late-revision",
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = ? WHERE source_asof = ?",
            [
                later_source_asof.replace(tzinfo=None),
                later_source_asof.replace(tzinfo=None),
            ],
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    second_session,
                    False,
                    first_session,
                    later_source_asof,
                )
            ],
            source="fixture",
            batch_id="calendar-late-revision",
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = ? WHERE source_asof = ?",
            [
                later_source_asof.replace(tzinfo=None),
                later_source_asof.replace(tzinfo=None),
            ],
        )
        persist_price_limit_rules(
            connection,
            [
                PriceLimitRule(
                    "SH",
                    "MAIN",
                    "NORMAL",
                    date(2010, 1, 1),
                    None,
                    Decimal("0.20"),
                    0,
                    Decimal("0.01"),
                    "late-fixture",
                    later_source_asof,
                )
            ],
        )
        connection.execute(
            "UPDATE price_limit_rules SET ingested_at = ? WHERE source_asof = ?",
            [
                later_source_asof.replace(tzinfo=None),
                later_source_asof.replace(tzinfo=None),
            ],
        )
        ingest_daily_bars(
            connection,
            [
                DailyBar(
                    instrument_id,
                    first_session,
                    "10.00",
                    "10.80",
                    "9.80",
                    "10.50",
                    180_000,
                    source_asof=later_source_asof,
                )
            ],
            source="fixture",
            batch_id="bars-later-revision",
        )
        connection.execute(
            "UPDATE daily_bar_versions SET ingested_at = ? WHERE source_asof = ?",
            [
                later_source_asof.replace(tzinfo=None),
                later_source_asof.replace(tzinfo=None),
            ],
        )

        result = load_execution_market_data(
            connection,
            [instrument_id],
            start_date=first_session,
            end_date=second_session,
            asof=dataset_cutoff,
        )

        assert result.sessions == (first_session, second_session)
        assert result.master_available_instruments == 1
        assert result.missing_master_count == 0
        assert result.missing_master_session_count == 0
        assert result.ambiguous_master_session_count == 0
        assert result.delisted_count == 0
        assert result.missing_bar_count == 0
        assert result.unknown_listing_date_count == 0
        assert result.ambiguous_bar_count == 0
        assert result.missing_classification_count == 0
        assert result.missing_previous_close_count == 0
        assert result.missing_price_rule_count == 0
        assert result.unknown_limit_count == 0
        first = result.bars_by_date[first_session][instrument_id]
        second = result.bars_by_date[second_session][instrument_id]
        assert first.close == Decimal("10.50")
        assert first.limit_state == LimitState.NORMAL
        assert first.upper_limit == Decimal("11.00")
        assert first.lower_limit == Decimal("9.00")
        assert second.limit_state == LimitState.NORMAL
        assert second.upper_limit == Decimal("12.10")
        assert second.lower_limit == Decimal("9.90")
        assert result.limitations
        assert result.warnings == ()

        backtest = run_backtest(
            [],
            sessions=result.sessions,
            bars_by_date=result.bars_by_date,
            config=BacktestConfig(
                initial_cash=Decimal("10000"),
                execution_costs=ExecutionCostConfig(
                    commission_rate=Decimal("0.0003"),
                    minimum_commission=Decimal("5"),
                    stamp_tax_rate=Decimal("0.0005"),
                    transfer_fee_rate=Decimal("0.00001"),
                    slippage_bps=Decimal("10"),
                ),
            ),
            input_limitations=result.limitations,
        )
        assert len(backtest.equity_curve) == 2
        assert all(
            limitation in backtest.assumptions
            for limitation in result.limitations
        )
    finally:
        connection.close()


def test_execution_data_rejects_non_common_exchange_calendars(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH",
                    "600000",
                    "SH",
                    "Shanghai",
                    "stock",
                    "active",
                    datetime(2026, 12, 17, 8, tzinfo=UTC),
                    date(2010, 1, 1),
                ),
                Instrument(
                    "000001.SZ",
                    "000001",
                    "SZ",
                    "Shenzhen",
                    "stock",
                    "active",
                    datetime(2026, 12, 17, 8, tzinfo=UTC),
                    date(2010, 1, 1),
                ),
            ],
            source="fixture",
            batch_id="master",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    date(2026, 12, 18),
                    True,
                    date(2026, 12, 17),
                    datetime(2026, 12, 17, 8, tzinfo=UTC),
                ),
                TradingSession(
                    "SZ",
                    date(2026, 12, 19),
                    True,
                    date(2026, 12, 18),
                    datetime(2026, 12, 17, 8, tzinfo=UTC),
                ),
            ],
            source="fixture",
            batch_id="calendar",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = source_asof"
        )
        try:
            load_execution_market_data(
                connection,
                ["600000.SH", "000001.SZ"],
                start_date=date(2026, 12, 18),
                end_date=date(2026, 12, 19),
                asof=datetime(2026, 12, 22, 23, tzinfo=UTC),
            )
        except LookupError as exc:
            assert "same open-session dates" in str(exc)
        else:
            raise AssertionError("different exchange sessions must be rejected")
    finally:
        connection.close()


def test_execution_data_rejects_more_than_1000_instruments_before_query():
    with pytest.raises(ValueError, match="1000 instruments"):
        load_execution_market_data(
            None,
            [f"{index:06d}.SH" for index in range(1001)],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 2),
            asof=datetime(2026, 1, 3, tzinfo=UTC),
        )


def test_execution_data_rejects_more_than_250_sessions_before_bar_loading(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    first_date = date(2026, 1, 1)
    source_asof = datetime(2025, 12, 31, 8, tzinfo=UTC)
    sessions = [
        date.fromordinal(first_date.toordinal() + index)
        for index in range(251)
    ]
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    "600000.SH",
                    "600000",
                    "SH",
                    "Alpha",
                    "stock",
                    "active",
                    source_asof,
                    date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="master",
        )
        import_trading_calendar(
            connection,
            [
                TradingSession(
                    "SH",
                    trade_date,
                    True,
                    sessions[index - 1] if index else None,
                    source_asof,
                )
                for index, trade_date in enumerate(sessions)
            ],
            source="fixture",
            batch_id="calendar",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = source_asof"
        )

        with pytest.raises(ValueError, match="250 sessions"):
            load_execution_market_data(
                connection,
                ["600000.SH"],
                start_date=sessions[0],
                end_date=sessions[-1],
                asof=datetime(2027, 1, 1, tzinfo=UTC),
            )
    finally:
        connection.close()


def test_benchmark_loader_is_bounded_to_asof_eligible_index_closes(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    asof = datetime(2026, 12, 22, 23, tzinfo=UTC)
    source_asof = datetime(2026, 12, 21, 8, tzinfo=UTC)
    try:
        import_index_bars(
            connection,
            [
                IndexBar(
                    "000300.SH",
                    date(2026, 12, 18),
                    "100",
                    "101",
                    "99",
                    "100.5",
                    1000,
                    source_asof=source_asof,
                ),
                IndexBar(
                    "000300.SH",
                    date(2026, 12, 21),
                    "100.5",
                    "102",
                    "100",
                    "101.5",
                    1000,
                    source_asof=source_asof,
                ),
                IndexBar(
                    "000300.SH",
                    date(2026, 12, 22),
                    "101.5",
                    "103",
                    "101",
                    "102.5",
                    1000,
                    source_asof=datetime(2026, 12, 23, 8, tzinfo=UTC),
                ),
                IndexBar(
                    "000001.SH",
                    date(2026, 12, 21),
                    "3000",
                    "3010",
                    "2990",
                    "3005",
                    1000,
                    source_asof=source_asof,
                ),
            ],
            source="fixture",
            batch_id="index-bars",
        )
        connection.execute("UPDATE index_daily_bars SET ingested_at = source_asof")
        connection.execute(
            "UPDATE index_daily_bar_versions SET ingested_at = source_asof"
        )
        closes = load_benchmark_closes(
            connection,
            "000300.SH",
            start_date=date(2026, 12, 18),
            end_date=date(2026, 12, 22),
            asof=asof,
        )
        assert closes == {
            date(2026, 12, 18): Decimal("100.5"),
            date(2026, 12, 21): Decimal("101.5"),
        }
    finally:
        connection.close()


def test_benchmark_loader_keeps_historical_source_revisions(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    trade_date = date(2026, 12, 18)
    old_asof = datetime(2026, 12, 18, 8, tzinfo=UTC)
    new_asof = datetime(2026, 12, 21, 8, tzinfo=UTC)
    try:
        import_index_bars(
            connection,
            [
                IndexBar(
                    "000300.SH",
                    trade_date,
                    "100",
                    "101",
                    "99",
                    "100",
                    1000,
                    source_asof=old_asof,
                )
            ],
            source="provider",
            batch_id="index-old",
        )
        import_index_bars(
            connection,
            [
                IndexBar(
                    "000300.SH",
                    trade_date,
                    "100",
                    "102",
                    "99",
                    "101",
                    1100,
                    source_asof=new_asof,
                )
            ],
            source="provider",
            batch_id="index-new",
        )
        connection.execute(
            "UPDATE index_daily_bar_versions SET ingested_at = source_asof"
        )
        historical = load_benchmark_closes(
            connection,
            "000300.SH",
            start_date=trade_date,
            end_date=trade_date,
            asof=datetime(2026, 12, 19, 23, tzinfo=UTC),
        )
        current = load_benchmark_closes(
            connection,
            "000300.SH",
            start_date=trade_date,
            end_date=trade_date,
            asof=datetime(2026, 12, 22, 23, tzinfo=UTC),
        )

        assert historical == {trade_date: Decimal("100.000000")}
        assert current == {trade_date: Decimal("101.000000")}
        assert connection.execute(
            "SELECT count(*) FROM index_daily_bar_versions"
        ).fetchone()[0] == 2
    finally:
        connection.close()


def test_benchmark_loader_fails_closed_on_same_timestamp_payload_conflicts(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    trade_date = date(2026, 12, 18)
    source_asof = datetime(2026, 12, 18, 8, tzinfo=UTC)
    try:
        import_index_bars(
            connection,
            [
                IndexBar(
                    "000300.SH",
                    trade_date,
                    "100",
                    "101",
                    "99",
                    "100",
                    1000,
                    source_asof=source_asof,
                ),
                IndexBar(
                    "000300.SH",
                    trade_date,
                    "100",
                    "102",
                    "99",
                    "101",
                    1100,
                    source_asof=source_asof,
                ),
            ],
            source="provider",
            batch_id="index-conflict",
        )
        connection.execute(
            "UPDATE index_daily_bar_versions SET ingested_at = source_asof"
        )
        closes = load_benchmark_closes(
            connection,
            "000300.SH",
            start_date=trade_date,
            end_date=trade_date,
            asof=datetime(2026, 12, 19, 23, tzinfo=UTC),
        )

        assert closes == {}
        assert connection.execute(
            "SELECT count(*) FROM index_daily_bar_versions"
        ).fetchone()[0] == 2
    finally:
        connection.close()
