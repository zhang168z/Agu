from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from agu.backtest import BacktestConfig, BacktestOrder, run_backtest
from agu.backtest_data import ExecutionMarketData
from agu.config import Settings
from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    OrderRequest,
    OrderSide,
)
from agu.main import create_app
from agu.price_limits import LimitState
from agu.technical_strategy import (
    TechnicalMomentumConfig,
    TechnicalScreenAudit,
    TechnicalSignalDecision,
    TechnicalSignalSchedule,
    TechnicalStrategyBacktest,
)


class FakeConnection:
    def close(self):
        return None


def test_technical_momentum_backtest_api_returns_signal_audit_and_execution(monkeypatch, tmp_path):
    import agu.api.backtests as api_backtests

    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    settings.data_dir.mkdir(parents=True)
    (settings.data_dir / "agu.duckdb").touch()
    signal_date = date(2026, 1, 5)
    execution_date = date(2026, 1, 6)
    sessions = (signal_date, execution_date)
    order = BacktestOrder(
        signal_date,
        OrderRequest("600000.SH", execution_date, OrderSide.BUY, 100),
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
        limitations=("versioned execution fixture",),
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
    backtest_result = run_backtest(
        [order],
        sessions=sessions,
        bars_by_date=market_data.bars_by_date,
        config=backtest_config,
        input_limitations=(*market_data.limitations, "event-time signal cutoff"),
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
        audits=(
            TechnicalScreenAudit(
                trade_date=signal_date,
                decision_asof=datetime(2026, 1, 6, 1, tzinfo=UTC),
                observed_instruments=20,
                eligible_instruments=15,
                universe_instruments=20,
                classification_coverage_pct=100.0,
                selected_orders=1,
                excluded_by_reason={"score_below_minimum": 4},
                warnings=(),
            ),
        ),
        limitations=("event-time signal cutoff",),
        entry_candidates=(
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
    )
    strategy_result = TechnicalStrategyBacktest(
        strategy_name="technical_momentum_with_risk_exits",
        strategy_config=TechnicalMomentumConfig(exchanges=("SH",)),
        signal_schedule=schedule,
        execution_data=market_data,
        result=backtest_result,
        point_in_time_exit_bars={},
        first_signal_date=None,
    )
    monkeypatch.setattr(
        api_backtests,
        "open_api_database",
        lambda *args, **kwargs: FakeConnection(),
    )
    monkeypatch.setattr(
        api_backtests,
        "_build_benchmark_comparison",
        lambda *args, **kwargs: api_backtests.BacktestBenchmarkResponse(
            index_id="000300.SH",
            observation_count=0,
            benchmark_total_return_pct=None,
            benchmark_annualized_return_pct=None,
            excess_return_pct=None,
            beta=None,
            tracking_error_pct=None,
            information_ratio=None,
            available=False,
            unavailable_reason="Benchmark fixture omitted.",
        ),
    )
    captured = {}

    def fake_run(*args, **kwargs):
        captured.update(kwargs)
        return strategy_result

    monkeypatch.setattr(
        api_backtests,
        "run_technical_momentum_backtest",
        fake_run,
    )
    client = TestClient(create_app(settings))

    response = client.post(
        "/api/v1/backtests/technical-momentum",
        json={
            "start_date": signal_date.isoformat(),
            "end_date": execution_date.isoformat(),
            "data_asof": "2026-01-10T00:00:00+00:00",
            "initial_cash": "10000",
            "exchanges": ["SH"],
            "stop_loss_fraction": "0.06",
            "trailing_stop_fraction": "0.12",
            "max_holding_sessions": 30,
            "trend_exit_sessions": 15,
            "commission_rate": "0",
            "minimum_commission": "0",
            "stamp_tax_rate": "0",
            "transfer_fee_rate": "0",
            "slippage_bps": "0",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["strategy_name"] == "technical_momentum_with_risk_exits"
    assert captured["strategy_config"].stop_loss_fraction == Decimal("0.06")
    assert captured["strategy_config"].trailing_stop_fraction == Decimal("0.12")
    assert captured["strategy_config"].max_holding_sessions == 30
    assert captured["strategy_config"].trend_exit_sessions == 15
    assert payload["session_count"] == 2
    assert payload["screen_count"] == 1
    assert payload["selected_signal_count"] == 1
    assert payload["candidate_signal_count"] == 1
    assert payload["candidate_signals"][0]["instrument_id"] == "600000.SH"
    assert payload["signals"][0]["instrument_id"] == "600000.SH"
    assert payload["signals"][0]["quantity"] == 100
    assert payload["screens"][0]["excluded_by_reason"]["score_below_minimum"] == 4
    assert payload["metrics"]["filled_order_count"] == 1
    assert payload["trades"][0]["status"] == "filled"
    assert "event-time signal cutoff" in payload["assumptions"]
