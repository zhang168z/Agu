from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal

import duckdb
import pytest

from agu.backtest import BacktestConfig, BacktestOrder
from agu.backtest_data import ExecutionMarketData
from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    OrderRequest,
    OrderSide,
)
from agu.price_limits import LimitState
from agu.technical_screen import TechnicalCandidate, TechnicalScreen
from agu.technical_strategy import (
    TechnicalMomentumConfig,
    TechnicalSignalDecision,
    TechnicalSignalSchedule,
    _decision_cutoff,
    generate_technical_order_schedule,
    load_a_share_sessions,
    run_technical_momentum_backtest,
)


def _calendar_connection():
    connection = duckdb.connect(":memory:")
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


def _insert_calendar(connection, exchange, trade_date, previous_date, digest):
    connection.execute(
        "INSERT INTO trade_calendar_versions VALUES (?, ?, TRUE, ?, ?, ?, ?)",
        [
            exchange,
            trade_date,
            previous_date,
            datetime(2026, 1, 1),
            datetime(2026, 1, 1),
            digest,
        ],
    )


def test_load_a_share_sessions_checks_common_sessions_and_calendar_continuity():
    connection = _calendar_connection()
    try:
        sessions = [date(2026, 1, day) for day in (5, 6, 7)]
        for exchange in ("SH", "SZ", "BJ"):
            for index, session in enumerate(sessions):
                _insert_calendar(
                    connection,
                    exchange,
                    session,
                    sessions[index - 1] if index else None,
                    f"{exchange}-{index}",
                )
        result = load_a_share_sessions(
            connection,
            start_date=sessions[0],
            end_date=sessions[-1],
            asof=datetime(2026, 1, 10, tzinfo=UTC),
        )
        assert result == tuple(sessions)
    finally:
        connection.close()


def test_load_a_share_sessions_fails_closed_on_calendar_gap():
    connection = _calendar_connection()
    try:
        sessions = [date(2026, 1, day) for day in (5, 6, 7)]
        for exchange in ("SH", "SZ", "BJ"):
            for index, session in enumerate(sessions):
                if exchange == "SZ" and index == 1:
                    continue
                _insert_calendar(
                    connection,
                    exchange,
                    session,
                    sessions[index - 1] if index else None,
                    f"{exchange}-{index}",
                )
        with pytest.raises(LookupError, match="same open sessions"):
            load_a_share_sessions(
                connection,
                start_date=sessions[0],
                end_date=sessions[-1],
                asof=datetime(2026, 1, 10, tzinfo=UTC),
            )
    finally:
        connection.close()


def test_load_a_share_sessions_rejects_conflicting_calendar_versions():
    connection = _calendar_connection()
    try:
        sessions = [date(2026, 1, day) for day in (5, 6)]
        for exchange in ("SH", "SZ", "BJ"):
            for index, session in enumerate(sessions):
                _insert_calendar(
                    connection,
                    exchange,
                    session,
                    sessions[index - 1] if index else None,
                    f"{exchange}-{index}",
                )
        _insert_calendar(
            connection,
            "SH",
            sessions[1],
            sessions[0],
            "conflicting-sh-session",
        )
        with pytest.raises(LookupError, match="ambiguous point-in-time calendar"):
            load_a_share_sessions(
                connection,
                start_date=sessions[0],
                end_date=sessions[-1],
                asof=datetime(2026, 1, 10, tzinfo=UTC),
            )
    finally:
        connection.close()


def _candidate(
    instrument_id,
    *,
    trade_date,
    score,
    risk_flags=(),
):
    return TechnicalCandidate(
        instrument_id=instrument_id,
        name=instrument_id,
        exchange="SH",
        board="MAIN",
        security_status="NORMAL",
        trade_date=trade_date,
        close=10.0,
        history_bars=120,
        quality_status="ready",
        return_5d_pct=2.0,
        return_20d_pct=6.0,
        sma20=10.0,
        sma60=9.5,
        rsi14=60.0,
        relative_volume20=1.5,
        atr14_pct=3.0,
        score=score,
        reasons=("positive_20_session_momentum",),
        risk_flags=tuple(risk_flags),
    )


def test_signal_schedule_uses_preopen_cutoff_and_blocks_risk_flags(monkeypatch):
    import agu.technical_strategy as strategy

    sessions = tuple(
        date(2026, 1, 1) + timedelta(days=index)
        for index in range(61)
    )
    selected_candidate = _candidate(
        "600000.SH",
        trade_date=sessions[-2],
        score=5,
    )
    blocked_candidate = _candidate(
        "600001.SH",
        trade_date=sessions[-2],
        score=8,
        risk_flags=("special_treatment_or_risk_status",),
    )
    stale_candidate = _candidate(
        "600002.SH",
        trade_date=sessions[-3],
        score=9,
    )
    observed = {}

    def fake_screen(
        connection,
        trade_date,
        *,
        asof,
        limit,
        lookback_sessions,
        exchanges,
    ):
        observed["screen_asof"] = asof
        return TechnicalScreen(
            trade_date=trade_date,
            asof=asof.astimezone(UTC),
            observed_instruments=2,
            eligible_instruments=2,
            excluded_instruments=0,
            lookback_sessions=lookback_sessions,
            universe_instruments=2,
            universe_classification_coverage_pct=100.0,
            universe_data_warnings=(),
            items=(selected_candidate, blocked_candidate, stale_candidate),
        )

    def fake_next_session_check(
        connection,
        *,
        exchange,
        signal_date,
        next_session,
        asof,
    ):
        observed["calendar_asof"] = asof
        observed["next_session"] = next_session
        return True

    monkeypatch.setattr(strategy, "calculate_technical_screen", fake_screen)
    monkeypatch.setattr(strategy, "_next_session_is_known", fake_next_session_check)

    config = TechnicalMomentumConfig(
        max_positions=1,
        allocation_fraction=Decimal("0.6"),
        minimum_score=4,
        signal_frequency_sessions=1,
        lookback_sessions=60,
        screen_limit=10,
        exchanges=("SH",),
    )
    schedule = generate_technical_order_schedule(
        object(),
        sessions,
        initial_cash=Decimal("10000"),
        config=config,
    )

    expected_cutoff = _decision_cutoff(sessions[-1])
    assert len(schedule.orders) == 1
    assert schedule.orders[0].signal_date == sessions[-2]
    assert schedule.orders[0].execution_date == sessions[-1]
    assert schedule.orders[0].order.quantity == 500
    assert observed["screen_asof"] == expected_cutoff
    assert observed["calendar_asof"] == expected_cutoff
    assert observed["next_session"] == sessions[-1]
    assert schedule.audits[0].excluded_by_reason["excluded_risk_flags"] == 1
    assert schedule.audits[0].excluded_by_reason["event_date_mismatch"] == 1
    assert schedule.decisions[0].decision_asof == expected_cutoff
    assert schedule.decisions[0].reference_close == Decimal("10.0")


def test_signal_schedule_caps_point_in_time_screen_count():
    sessions = tuple(
        date(2026, 1, 1) + timedelta(days=index)
        for index in range(311)
    )
    config = TechnicalMomentumConfig(
        signal_frequency_sessions=1,
        lookback_sessions=60,
        exchanges=("SH",),
    )
    with pytest.raises(ValueError, match="exceeds 250 point-in-time screens"):
        generate_technical_order_schedule(
            object(),
            sessions,
            initial_cash=Decimal("10000"),
            config=config,
        )


def test_decision_cutoff_is_nine_am_china_time_before_open():
    next_session = date(2026, 1, 6)
    cutoff = _decision_cutoff(next_session)
    assert cutoff == datetime.combine(
        next_session,
        time(9, 0),
        tzinfo=timezone(timedelta(hours=8)),
    )
    assert cutoff.astimezone(UTC).hour == 1


def test_strategy_backtest_connects_signals_to_realized_execution_data(monkeypatch):
    import agu.technical_strategy as strategy

    signal_date = date(2026, 1, 5)
    execution_date = date(2026, 1, 6)
    sessions = (signal_date, execution_date)
    order = BacktestOrder(
        signal_date,
        OrderRequest("600000.SH", execution_date, OrderSide.BUY, 100),
    )
    schedule = TechnicalSignalSchedule(
        orders=(order,),
        decisions=(
            TechnicalSignalDecision(
                signal_date=signal_date,
                decision_asof=datetime(2026, 1, 6, 1, tzinfo=UTC),
                execution_date=execution_date,
                instrument_id="600000.SH",
                score=5,
                reasons=("positive_20_session_momentum",),
                risk_flags=(),
                reference_close=Decimal("10"),
                quantity=100,
            ),
        ),
        audits=(),
        limitations=("test signal cutoff",),
    )
    bar = DailyExecutionBar(
        instrument_id="600000.SH",
        trade_date=execution_date,
        open_price=Decimal("10"),
        high=Decimal("10.5"),
        low=Decimal("9.8"),
        close=Decimal("10.2"),
        volume=100_000,
        tick_size=Decimal("0.01"),
        limit_state=LimitState.NO_LIMIT,
    )
    market_data = ExecutionMarketData(
        asof=datetime(2026, 1, 10, tzinfo=UTC),
        sessions=sessions,
        bars_by_date={signal_date: {}, execution_date: {"600000.SH": bar}},
        requested_instruments=1,
        master_available_instruments=1,
        missing_master_count=0,
        ambiguous_master_count=0,
        not_yet_listed_count=0,
        delisted_count=0,
        unknown_listing_date_count=0,
        missing_bar_count=0,
        ambiguous_bar_count=0,
        missing_classification_count=0,
        ambiguous_classification_count=0,
        listing_date_conflict_count=0,
        missing_previous_close_count=0,
        missing_price_rule_count=0,
        ambiguous_price_rule_count=0,
        invalid_bar_count=0,
        unknown_limit_count=0,
        limitations=("execution data fixture",),
    )
    monkeypatch.setattr(strategy, "load_a_share_sessions", lambda *args, **kwargs: sessions)
    monkeypatch.setattr(
        strategy,
        "generate_technical_order_schedule",
        lambda *args, **kwargs: schedule,
    )
    monkeypatch.setattr(
        strategy,
        "load_execution_market_data",
        lambda *args, **kwargs: market_data,
    )
    backtest_config = BacktestConfig(
        initial_cash=Decimal("10000"),
        execution_costs=ExecutionCostConfig(
            commission_rate=Decimal("0"),
            minimum_commission=Decimal("0"),
            stamp_tax_rate=Decimal("0"),
            transfer_fee_rate=Decimal("0"),
            slippage_bps=Decimal("0"),
        ),
    )

    result = run_technical_momentum_backtest(
        object(),
        start_date=signal_date,
        end_date=execution_date,
        data_asof=datetime(2026, 1, 10, tzinfo=UTC),
        backtest_config=backtest_config,
        strategy_config=TechnicalMomentumConfig(exchanges=("SH",)),
    )
    assert result.strategy_name == "technical_momentum_buy_and_hold_baseline"
    assert result.result.metrics.order_count == 1
    assert result.result.metrics.filled_order_count == 1
    assert result.result.trades[0].result.fill_price == Decimal("10.00")
    assert "test signal cutoff" in result.result.assumptions
    assert "execution data fixture" in result.result.assumptions


def test_strategy_config_rejects_overallocation():
    with pytest.raises(ValueError, match="cannot exceed 1"):
        TechnicalMomentumConfig(
            max_positions=10,
            allocation_fraction=Decimal("0.2"),
        )
