from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import duckdb
import pytest

from agu.backtest import BacktestConfig, BacktestOrder
from agu.backtest_data import ExecutionMarketData
from agu.config import Settings
from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    OrderRequest,
    OrderSide,
)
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
from agu.technical_screen import TechnicalCandidate, TechnicalScreen
from agu.technical_strategy import (
    TechnicalMomentumConfig,
    TechnicalSignalDecision,
    TechnicalSignalSchedule,
    _decision_cutoff,
    generate_technical_order_schedule,
    load_a_share_sessions,
    replay_technical_momentum_execution,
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


def test_load_a_share_sessions_ignores_calendar_revision_published_after_preopen():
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
        late_revision = datetime(2026, 1, 6, 2, tzinfo=UTC)
        connection.execute(
            "INSERT INTO trade_calendar_versions VALUES (?, ?, FALSE, ?, ?, ?, ?)",
            [
                "SH",
                sessions[1],
                sessions[0],
                late_revision.replace(tzinfo=None),
                late_revision.replace(tzinfo=None),
                "late-closed-session",
            ],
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
        decision_session,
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
        inactive_status_count=0,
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
    monkeypatch.setattr(
        strategy,
        "_load_point_in_time_exit_bars",
        lambda *args, **kwargs: {},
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
    assert result.strategy_name == "technical_momentum_with_risk_exits"
    assert result.result.metrics.order_count == 1
    assert result.result.metrics.filled_order_count == 1
    assert result.result.trades[0].result.fill_price == Decimal("10.00")
    assert "test signal cutoff" in result.result.assumptions
    assert "execution data fixture" in result.result.assumptions

    higher_cost_config = BacktestConfig(
        initial_cash=Decimal("10000"),
        execution_costs=ExecutionCostConfig(
            commission_rate=Decimal("0.01"),
            minimum_commission=Decimal("0"),
            stamp_tax_rate=Decimal("0"),
            transfer_fee_rate=Decimal("0"),
            slippage_bps=Decimal("100"),
        ),
    )
    replayed = replay_technical_momentum_execution(result, higher_cost_config)
    assert replayed.signal_schedule is result.signal_schedule
    assert replayed.execution_data is result.execution_data
    assert replayed.result.metrics.order_count == result.result.metrics.order_count
    assert replayed.result.trades[0].result.fill_price == Decimal("10.10")
    assert replayed.result.metrics.total_fees > result.result.metrics.total_fees


def _weekdays(end, count):
    values = []
    current = end
    while len(values) < count:
        if current.weekday() < 5:
            values.append(current)
        current -= timedelta(days=1)
    return list(reversed(values))


def test_technical_strategy_uses_event_time_versions_and_executes_next_session(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    end_date = date(2026, 12, 18)
    full_sessions = _weekdays(end_date, 66)
    start_date = full_sessions[1]
    signal_date = full_sessions[60]
    execution_date = full_sessions[61]
    reference_asof = datetime(2026, 9, 1, 7, tzinfo=UTC)
    classification_asof = datetime(2026, 9, 1, 7, 30, tzinfo=UTC)
    instrument_id = "600000.SH"
    try:
        import_instruments(
            connection,
            [
                Instrument(
                    instrument_id,
                    "600000",
                    "SH",
                    "Momentum",
                    "stock",
                    "active",
                    reference_asof,
                    date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="technical-strategy-master",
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
                    classification_asof,
                    date(2010, 1, 1),
                )
            ],
            source="fixture",
            batch_id="technical-strategy-classification",
        )
        calendar = [
            TradingSession(
                "SH",
                session,
                True,
                full_sessions[index - 1] if index else session - timedelta(days=1),
                reference_asof,
            )
            for index, session in enumerate(full_sessions)
        ]
        import_trading_calendar(
            connection,
            calendar,
            source="fixture",
            batch_id="technical-strategy-calendar",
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
                    reference_asof,
                )
            ],
        )

        bars = []
        for index, session in enumerate(full_sessions):
            close = Decimal("10") + Decimal(index) * Decimal("0.05")
            volume = 200_000 if session == signal_date else 100_000
            bars.append(
                DailyBar(
                    instrument_id,
                    session,
                    close,
                    close + Decimal("0.10"),
                    close - Decimal("0.10"),
                    close,
                    volume,
                    close * volume,
                    datetime.combine(session, time(8), UTC),
                )
            )
        ingest_daily_bars(
            connection,
            bars,
            source="fixture",
            batch_id="technical-strategy-bars",
        )
        connection.execute(
            "UPDATE instrument_master_versions SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE trade_calendar_versions SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE instrument_classifications SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE price_limit_rules SET ingested_at = source_asof"
        )
        connection.execute(
            "UPDATE daily_bar_versions SET ingested_at = source_asof"
        )

        decision_asof = _decision_cutoff(execution_date)
        original_close = Decimal("10") + Decimal(60) * Decimal("0.05")
        late_source_asof = decision_asof.astimezone(UTC) + timedelta(hours=1)
        ingest_daily_bars(
            connection,
            [
                DailyBar(
                    instrument_id,
                    signal_date,
                    Decimal("99"),
                    Decimal("100"),
                    Decimal("98"),
                    Decimal("99"),
                    10_000,
                    Decimal("990000"),
                    late_source_asof,
                )
            ],
            source="fixture",
            batch_id="late-signal-bar-revision",
        )
        connection.execute(
            """
            UPDATE daily_bar_versions
            SET ingested_at = ?
            WHERE instrument_id = ? AND trade_date = ? AND source_asof = ?
            """,
            [
                late_source_asof.astimezone(UTC).replace(tzinfo=None),
                instrument_id,
                signal_date,
                late_source_asof.astimezone(UTC).replace(tzinfo=None),
            ],
        )

        result = run_technical_momentum_backtest(
            connection,
            start_date=start_date,
            end_date=end_date,
            data_asof=datetime(2026, 12, 22, 23, tzinfo=UTC),
            backtest_config=BacktestConfig(
                initial_cash=Decimal("100000"),
                execution_costs=ExecutionCostConfig(
                    commission_rate=Decimal("0"),
                    minimum_commission=Decimal("0"),
                    stamp_tax_rate=Decimal("0"),
                    transfer_fee_rate=Decimal("0"),
                    slippage_bps=Decimal("0"),
                ),
            ),
            strategy_config=TechnicalMomentumConfig(
                max_positions=1,
                allocation_fraction=Decimal("0.5"),
                minimum_score=1,
                signal_frequency_sessions=1,
                lookback_sessions=60,
                screen_limit=10,
                exchanges=("SH",),
                excluded_risk_flags=(),
                rebalance_every_screens=20,
            ),
        )

        assert result.signal_schedule.decisions
        decision = result.signal_schedule.decisions[0]
        assert decision.signal_date == signal_date
        assert decision.execution_date == execution_date
        assert decision.decision_asof == decision_asof
        assert decision.reference_close == original_close
        assert result.result.metrics.filled_order_count == 1
        assert result.execution_data.bars_by_date[execution_date][
            instrument_id
        ].limit_state == LimitState.NORMAL
        assert result.result.trades[0].result.status.value == "filled"
        assert any(
            "Initial entries use the first screen" in limitation
            for limitation in result.result.assumptions
        )
    finally:
        connection.close()


def test_strategy_config_rejects_overallocation():
    with pytest.raises(ValueError, match="cannot exceed 1"):
        TechnicalMomentumConfig(
            max_positions=10,
            allocation_fraction=Decimal("0.2"),
        )


def test_technical_momentum_rejects_more_than_250_sessions_before_screening(monkeypatch):
    sessions = tuple(
        date.fromordinal(date(2026, 1, 1).toordinal() + index)
        for index in range(251)
    )
    monkeypatch.setattr(
        "agu.technical_strategy.load_a_share_sessions",
        lambda *args, **kwargs: sessions,
    )
    monkeypatch.setattr(
        "agu.technical_strategy.generate_technical_order_schedule",
        lambda *args, **kwargs: pytest.fail("screening must not start for oversized runs"),
    )
    costs = ExecutionCostConfig(
        commission_rate=Decimal("0"),
        minimum_commission=Decimal("0"),
        stamp_tax_rate=Decimal("0"),
        transfer_fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    with pytest.raises(ValueError, match="250 sessions"):
        run_technical_momentum_backtest(
            None,
            start_date=sessions[0],
            end_date=sessions[-1],
            data_asof=datetime.combine(sessions[-1], time(12), tzinfo=UTC),
            backtest_config=BacktestConfig(
                initial_cash=Decimal("10000"),
                execution_costs=costs,
            ),
        )


def test_technical_momentum_rejects_more_than_1000_unique_instruments_before_loading(
    monkeypatch,
):
    sessions = (date(2026, 1, 5), date(2026, 1, 6))
    orders = [
        BacktestOrder(
            signal_date=sessions[0],
            order=OrderRequest(
                instrument_id=f"{index:06d}.SH",
                trade_date=sessions[1],
                side=OrderSide.BUY,
                quantity=100,
            ),
        )
        for index in range(1001)
    ]
    monkeypatch.setattr(
        "agu.technical_strategy.load_a_share_sessions",
        lambda *args, **kwargs: sessions,
    )
    monkeypatch.setattr(
        "agu.technical_strategy.generate_technical_order_schedule",
        lambda *args, **kwargs: SimpleNamespace(orders=orders),
    )
    monkeypatch.setattr(
        "agu.technical_strategy.load_execution_market_data",
        lambda *args, **kwargs: pytest.fail("execution loading must not start"),
    )
    costs = ExecutionCostConfig(
        commission_rate=Decimal("0"),
        minimum_commission=Decimal("0"),
        stamp_tax_rate=Decimal("0"),
        transfer_fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    with pytest.raises(ValueError, match="1000 unique instruments"):
        run_technical_momentum_backtest(
            None,
            start_date=sessions[0],
            end_date=sessions[-1],
            data_asof=datetime.combine(sessions[-1], time(12), tzinfo=UTC),
            backtest_config=BacktestConfig(
                initial_cash=Decimal("10000"),
                execution_costs=costs,
            ),
        )


def test_exit_callback_schedules_next_session_stop_loss():
    from agu.backtest import BacktestSessionState
    from agu.execution import PositionLot
    from agu.technical_strategy import _build_exit_callback

    sessions = (
        date(2026, 1, 5),
        date(2026, 1, 6),
        date(2026, 1, 7),
        date(2026, 1, 8),
    )
    callback = _build_exit_callback(
        sessions,
        TechnicalMomentumConfig(
            stop_loss_fraction=Decimal("0.08"),
            trailing_stop_fraction=Decimal("0.15"),
        ),
        {
            sessions[1]: {
                "600000.SH": (Decimal("9"), Decimal("9")),
            }
        },
    )
    state = BacktestSessionState(
        trade_date=sessions[1],
        next_session=sessions[2],
        cash=Decimal("0"),
        positions=(
            PositionLot("600000.SH", sessions[0], 100, Decimal("10")),
        ),
        marks={"600000.SH": Decimal("9")},
        bars={},
        session_trades=(),
    )
    orders = callback(state)
    assert len(orders) == 1
    assert orders[0].side == OrderSide.SELL
    assert orders[0].trade_date == sessions[2]
    assert orders[0].quantity == 100
    assert orders[0].signal_reason == "stop_loss"

    retry_state = BacktestSessionState(
        trade_date=sessions[2],
        next_session=sessions[3],
        cash=Decimal("0"),
        positions=state.positions,
        marks={"600000.SH": Decimal("10")},
        bars={},
        session_trades=(),
    )
    retry_orders = callback(retry_state)
    assert len(retry_orders) == 1
    assert retry_orders[0].signal_reason == "stop_loss"


def test_strategy_config_validates_risk_exit_parameters():
    with pytest.raises(ValueError, match="stop_loss_fraction"):
        TechnicalMomentumConfig(stop_loss_fraction=Decimal("1"))
    with pytest.raises(ValueError, match="max_holding_sessions"):
        TechnicalMomentumConfig(max_holding_sessions=251)



def test_exit_callback_schedules_next_session_close_below_moving_average():
    from agu.backtest import BacktestSessionState
    from agu.execution import PositionLot
    from agu.technical_strategy import _build_exit_callback

    sessions = tuple(
        date(2026, 1, 5) + timedelta(days=index) for index in range(21)
    )
    instrument_id = "600000.SH"
    bars_by_date = {}
    for index, session in enumerate(sessions[:20]):
        close = Decimal("9") if index == 19 else Decimal("10")
        bar = DailyExecutionBar(
            instrument_id=instrument_id,
            trade_date=session,
            open_price=close,
            high=Decimal("10"),
            low=Decimal("8.9"),
            close=close,
            volume=100_000,
            tick_size=Decimal("0.01"),
            limit_state=LimitState.NO_LIMIT,
        )
        bars_by_date[session] = {instrument_id: bar}

    callback = _build_exit_callback(
        sessions,
        TechnicalMomentumConfig(
            stop_loss_fraction=Decimal("0.5"),
            trailing_stop_fraction=Decimal("0.5"),
            max_holding_sessions=250,
            trend_exit_sessions=20,
        ),
        {
            session: {
                instrument_id: (bar.high, bar.close)
                for instrument_id, bar in bars.items()
            }
            for session, bars in bars_by_date.items()
        },
    )
    state = BacktestSessionState(
        trade_date=sessions[19],
        next_session=sessions[20],
        cash=Decimal("0"),
        positions=(
            PositionLot(instrument_id, sessions[0], 100, Decimal("10")),
        ),
        marks={instrument_id: Decimal("9")},
        bars=bars_by_date[sessions[19]],
        session_trades=(),
    )

    orders = callback(state)

    assert len(orders) == 1
    assert orders[0].side == OrderSide.SELL
    assert orders[0].trade_date == sessions[20]
    assert orders[0].quantity == 100


def test_strategy_config_validates_trend_exit_window():
    with pytest.raises(ValueError, match="trend_exit_sessions"):
        TechnicalMomentumConfig(trend_exit_sessions=4)



def test_dynamic_candidate_queue_refills_vacant_slot_on_next_session():
    from agu.backtest import BacktestSessionState
    from agu.technical_strategy import _build_exit_callback

    sessions = tuple(
        date(2026, 1, 5) + timedelta(days=index) for index in range(4)
    )
    signal_date = sessions[2]
    candidate = TechnicalSignalDecision(
        signal_date=signal_date,
        decision_asof=datetime(2026, 1, 7, 1, tzinfo=UTC),
        execution_date=sessions[3],
        instrument_id="600001.SH",
        score=8,
        reasons=("positive_20_session_momentum",),
        risk_flags=(),
        reference_close=Decimal("10"),
        quantity=900,
    )
    callback = _build_exit_callback(
        sessions,
        TechnicalMomentumConfig(
            max_positions=1,
            allocation_fraction=Decimal("0.10"),
            cash_buffer_fraction=Decimal("0.05"),
            stop_loss_fraction=Decimal("0.5"),
            trailing_stop_fraction=Decimal("0.5"),
            max_holding_sessions=250,
            trend_exit_sessions=20,
        ),
        {},
        {signal_date: [candidate]},
        first_signal_date=sessions[1],
    )
    state = BacktestSessionState(
        trade_date=signal_date,
        next_session=sessions[3],
        cash=Decimal("10000"),
        positions=(),
        marks={},
        bars={},
        session_trades=(),
    )

    orders = callback(state)

    assert len(orders) == 1
    assert orders[0].instrument_id == "600001.SH"
    assert orders[0].side == OrderSide.BUY
    assert orders[0].trade_date == sessions[3]
    assert orders[0].quantity == 100
    assert orders[0].signal_reason == "portfolio_entry"


def test_periodic_rebalance_sells_overweight_and_buys_underweight_then_retries():
    from agu.backtest import BacktestSessionState
    from agu.execution import PositionLot
    from agu.technical_strategy import _build_exit_callback

    sessions = tuple(
        date(2026, 2, 2) + timedelta(days=index) for index in range(6)
    )
    candidates = {}
    for screen_date in sessions[1:4]:
        candidates[screen_date] = [
            TechnicalSignalDecision(
                signal_date=screen_date,
                decision_asof=datetime.combine(screen_date, time(1), UTC),
                execution_date=sessions[sessions.index(screen_date) + 1],
                instrument_id="600000.SH",
                score=9,
                reasons=("top_momentum",),
                risk_flags=(),
                reference_close=Decimal("10"),
                quantity=100,
            ),
            TechnicalSignalDecision(
                signal_date=screen_date,
                decision_asof=datetime.combine(screen_date, time(1), UTC),
                execution_date=sessions[sessions.index(screen_date) + 1],
                instrument_id="600001.SH",
                score=8,
                reasons=("positive_momentum",),
                risk_flags=(),
                reference_close=Decimal("10"),
                quantity=100,
            ),
        ]
    callback = _build_exit_callback(
        sessions,
        TechnicalMomentumConfig(
            max_positions=2,
            allocation_fraction=Decimal("0.5"),
            cash_buffer_fraction=Decimal("0.05"),
            rebalance_every_screens=2,
            stop_loss_fraction=Decimal("0.5"),
            trailing_stop_fraction=Decimal("0.5"),
            max_holding_sessions=250,
            trend_exit_sessions=20,
        ),
        {},
        candidates,
        first_signal_date=sessions[0],
    )
    state = BacktestSessionState(
        trade_date=sessions[3],
        next_session=sessions[4],
        cash=Decimal("5000"),
        positions=(
            PositionLot("600000.SH", sessions[0], 900, Decimal("10")),
        ),
        marks={"600000.SH": Decimal("10")},
        bars={},
        session_trades=(),
    )

    orders = callback(state)

    assert [(order.instrument_id, order.side, order.quantity) for order in orders] == [
        ("600000.SH", OrderSide.SELL, 300),
        ("600001.SH", OrderSide.BUY, 400),
    ]

    assert [order.signal_reason for order in orders] == [
        "portfolio_rebalance",
        "portfolio_rebalance",
    ]

    retry_state = BacktestSessionState(
        trade_date=sessions[4],
        next_session=sessions[5],
        cash=Decimal("5000"),
        positions=state.positions,
        marks=state.marks,
        bars={},
        session_trades=(),
    )
    retry_orders = callback(retry_state)
    assert [(order.instrument_id, order.side, order.quantity) for order in retry_orders] == [
        ("600000.SH", OrderSide.SELL, 300),
        ("600001.SH", OrderSide.BUY, 400),
    ]


def test_strategy_config_validates_rebalance_screen_interval():
    with pytest.raises(ValueError, match="rebalance_every_screens"):
        TechnicalMomentumConfig(rebalance_every_screens=21)


def test_signal_schedule_respects_shared_portfolio_allocation_budget(monkeypatch):
    import agu.technical_strategy as strategy

    sessions = tuple(
        date(2026, 1, 1) + timedelta(days=index) for index in range(61)
    )
    signal_date = sessions[-2]
    candidates = (
        _candidate("600000.SH", trade_date=signal_date, score=8),
        _candidate("600001.SH", trade_date=signal_date, score=7),
    )

    def fake_screen(connection, trade_date, **kwargs):
        return TechnicalScreen(
            trade_date=trade_date,
            asof=kwargs["asof"].astimezone(UTC),
            observed_instruments=2,
            eligible_instruments=2,
            excluded_instruments=0,
            lookback_sessions=kwargs["lookback_sessions"],
            universe_instruments=2,
            universe_classification_coverage_pct=100.0,
            universe_data_warnings=(),
            items=candidates if trade_date == signal_date else (),
        )

    monkeypatch.setattr(strategy, "calculate_technical_screen", fake_screen)
    monkeypatch.setattr(
        strategy, "_next_session_is_known", lambda *args, **kwargs: True
    )
    config = TechnicalMomentumConfig(
        max_positions=2,
        allocation_fraction=Decimal("0.5"),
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

    assert len(schedule.orders) == 2
    reference_notional = sum(
        (
            decision.reference_close * decision.quantity
            for decision in schedule.decisions
        ),
        start=Decimal("0"),
    )
    assert reference_notional <= Decimal("9500")
    assert [item.order.quantity for item in schedule.orders] == [400, 400]
