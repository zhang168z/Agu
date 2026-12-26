from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.price_limits import PriceLimitRule, persist_price_limit_rules
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    TradingSession,
    import_instrument_classifications,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def _seed_backtest_database(settings, *, status="active"):
    connection = initialize_database(settings)
    instrument_id = "600000.SH"
    signal_day = date(2026, 12, 18)
    execution_day = date(2026, 12, 21)
    previous_day = date(2026, 12, 17)
    source_asof = datetime(2026, 12, 17, 8, tzinfo=UTC)
    calendar_asof = datetime(2026, 12, 16, 8, tzinfo=UTC)
    import_instruments(
        connection,
        [
            Instrument(
                instrument_id,
                "600000",
                "SH",
                "Alpha",
                "stock",
                status,
                source_asof,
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
                source_asof,
                date(2010, 1, 1),
            )
        ],
        source="fixture",
        batch_id="classification",
    )
    import_trading_calendar(
        connection,
        [
            TradingSession("SH", previous_day, True, date(2026, 12, 16), calendar_asof),
            TradingSession("SH", signal_day, True, previous_day, calendar_asof),
            TradingSession("SH", execution_day, True, signal_day, calendar_asof),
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
                source_asof,
            )
        ],
    )
    ingest_daily_bars(
        connection,
        [
            DailyBar(
                instrument_id,
                previous_day,
                "9.90",
                "10.10",
                "9.80",
                "10.00",
                100_000,
                source_asof=source_asof,
            ),
            DailyBar(
                instrument_id,
                signal_day,
                "10.00",
                "10.50",
                "9.80",
                "10.20",
                120_000,
                source_asof=source_asof,
            ),
            DailyBar(
                instrument_id,
                execution_day,
                "10.20",
                "10.50",
                "10.00",
                "10.40",
                150_000,
                source_asof=source_asof,
            ),
        ],
        source="fixture",
        batch_id="bars",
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
    connection.execute(
        "UPDATE daily_bar_versions SET ingested_at = source_asof"
    )
    connection.close()
    return signal_day, execution_day


def _request_body(signal_day, execution_day):
    return {
        "instrument_ids": ["600000.SH"],
        "start_date": signal_day.isoformat(),
        "end_date": execution_day.isoformat(),
        "data_asof": "2026-12-22T23:00:00+00:00",
        "initial_cash": "10000",
        "commission_rate": "0.0003",
        "minimum_commission": "5",
        "stamp_tax_rate": "0.0005",
        "transfer_fee_rate": "0.00001",
        "slippage_bps": "10",
        "orders": [
            {
                "signal_date": signal_day.isoformat(),
                "execution_date": execution_day.isoformat(),
                "instrument_id": "600000.SH",
                "side": "buy",
                "quantity": 100,
                "lot_size": 100,
            }
        ],
    }


def test_backtest_api_runs_versioned_explicit_order_schedule(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    signal_day, execution_day = _seed_backtest_database(settings)
    client = TestClient(create_app(settings))

    response = client.post(
        "/api/v1/backtests/run",
        json=_request_body(signal_day, execution_day),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["session_count"] == 2
    assert payload["coverage"]["master_available_instruments"] == 1
    assert payload["coverage"]["inactive_status_count"] == 0
    assert payload["coverage"]["unknown_limit_count"] == 0
    assert payload["warnings"] == []
    assert payload["metrics"]["order_count"] == 1
    assert payload["metrics"]["filled_order_count"] == 1
    assert payload["benchmark_comparison"]["index_id"] == "000300.SH"
    assert payload["benchmark_comparison"]["available"] is False
    assert "missing" in payload["benchmark_comparison"]["unavailable_reason"]
    assert payload["trades"][0]["status"] == "filled"
    assert payload["trades"][0]["instrument_id"] == "600000.SH"
    assert Decimal(payload["equity_curve"][-1]["equity"]) == Decimal("10012.99")
    assert any("dataset cutoff" in item for item in payload["assumptions"])


def test_backtest_api_rejects_orders_not_scheduled_for_next_session(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    signal_day, execution_day = _seed_backtest_database(settings)
    body = _request_body(signal_day, execution_day)
    body["orders"][0]["execution_date"] = date(2026, 12, 22).isoformat()
    client = TestClient(create_app(settings))

    response = client.post("/api/v1/backtests/run", json=body)

    assert response.status_code == 422
    assert "next open session" in response.json()["detail"]


def test_backtest_api_requires_initialized_storage(tmp_path):
    settings = Settings(tmp_path / "missing-market", "INFO", 1, "512MB", 1, 1)
    client = TestClient(create_app(settings))
    body = _request_body(date(2026, 12, 18), date(2026, 12, 21))

    response = client.post("/api/v1/backtests/run", json=body)

    assert response.status_code == 409
    assert response.json()["detail"] == "Storage is not initialized."


@pytest.mark.parametrize("status", ["inactive", "terminated_listing", "终止上市"])
def test_backtest_api_excludes_inactive_status_and_reports_coverage(tmp_path, status):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    signal_day, execution_day = _seed_backtest_database(settings, status=status)
    client = TestClient(create_app(settings))

    response = client.post(
        "/api/v1/backtests/run",
        json=_request_body(signal_day, execution_day),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["coverage"]["inactive_status_count"] == 2
    assert payload["coverage"]["delisted_count"] == 0
    assert "inactive_status:2" in payload["warnings"]
    assert payload["metrics"]["filled_order_count"] == 0
    assert payload["metrics"]["unfilled_order_count"] == 1


def test_backtest_api_compares_strategy_with_selected_index_using_initial_cash(tmp_path):
    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    signal_day, execution_day = _seed_backtest_database(settings)
    connection = initialize_database(settings)
    source_asof = datetime(2026, 12, 17, 8, tzinfo=UTC)
    try:
        import_index_bars(
            connection,
            [
                IndexBar(
                    "000300.SH",
                    date(2026, 12, 17),
                    "100",
                    "100",
                    "100",
                    "100",
                    1000,
                    source_asof=source_asof,
                ),
                IndexBar(
                    "000300.SH",
                    signal_day,
                    "100",
                    "101",
                    "100",
                    "101",
                    1000,
                    source_asof=source_asof,
                ),
                IndexBar(
                    "000300.SH",
                    execution_day,
                    "101",
                    "102",
                    "101",
                    "102",
                    1000,
                    source_asof=source_asof,
                ),
            ],
            source="fixture",
            batch_id="benchmark",
        )
        connection.execute("UPDATE index_daily_bars SET ingested_at = source_asof")
        connection.execute(
            "UPDATE index_daily_bar_versions SET ingested_at = source_asof"
        )
    finally:
        connection.close()
    client = TestClient(create_app(settings))

    response = client.post(
        "/api/v1/backtests/run",
        json=_request_body(signal_day, execution_day),
    )

    assert response.status_code == 200
    comparison = response.json()["benchmark_comparison"]
    assert comparison["index_id"] == "000300.SH"
    assert comparison["available"] is True
    assert comparison["observation_count"] == 2
    assert Decimal(comparison["benchmark_total_return_pct"]) == Decimal("2.00")
    assert Decimal(comparison["excess_return_pct"]) == Decimal("-1.870100")


def test_cost_sensitivity_api_replays_same_schedule_with_alternate_costs(
    tmp_path,
    monkeypatch,
):
    from types import SimpleNamespace

    from agu.backtest import BacktestConfig, BacktestOrder, run_backtest
    from agu.execution import DailyExecutionBar, ExecutionCostConfig, OrderRequest, OrderSide
    from agu.price_limits import LimitState
    from agu.technical_strategy import (
        TechnicalMomentumConfig,
        TechnicalSignalSchedule,
        TechnicalStrategyBacktest,
    )

    settings = Settings(tmp_path / "market", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    connection.close()
    signal_day = date(2026, 12, 18)
    execution_day = date(2026, 12, 21)
    sessions = (signal_day, execution_day)
    order = BacktestOrder(
        signal_day,
        OrderRequest("600000.SH", execution_day, OrderSide.BUY, 100),
    )
    schedule = TechnicalSignalSchedule(
        orders=(order,),
        decisions=(),
        audits=(),
        limitations=(),
    )
    execution_bar = DailyExecutionBar(
        instrument_id="600000.SH",
        trade_date=execution_day,
        open_price=Decimal("10"),
        high=Decimal("10.5"),
        low=Decimal("9.8"),
        close=Decimal("10.2"),
        volume=100_000,
        tick_size=Decimal("0.01"),
        limit_state=LimitState.NO_LIMIT,
    )
    execution_data = SimpleNamespace(
        sessions=sessions,
        bars_by_date={signal_day: {}, execution_day: {"600000.SH": execution_bar}},
        limitations=(),
        warnings=(),
    )
    strategy_config = TechnicalMomentumConfig(exchanges=("SH",))
    base_costs = ExecutionCostConfig(
        commission_rate=Decimal("0"),
        minimum_commission=Decimal("0"),
        stamp_tax_rate=Decimal("0"),
        transfer_fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    base_config = BacktestConfig(
        initial_cash=Decimal("10000"),
        execution_costs=base_costs,
    )
    base_result = run_backtest(
        schedule.orders,
        sessions=sessions,
        bars_by_date=execution_data.bars_by_date,
        config=base_config,
    )
    template = TechnicalStrategyBacktest(
        strategy_name="technical_momentum_with_risk_exits",
        strategy_config=strategy_config,
        signal_schedule=schedule,
        execution_data=execution_data,
        result=base_result,
        point_in_time_exit_bars={},
        first_signal_date=None,
    )
    monkeypatch.setattr(
        "agu.api.backtests.run_technical_momentum_backtest",
        lambda *args, **kwargs: template,
    )
    client = TestClient(create_app(settings))

    response = client.post(
        "/api/v1/backtests/technical-momentum/cost-sensitivity",
        json={
            "start_date": signal_day.isoformat(),
            "end_date": execution_day.isoformat(),
            "data_asof": "2026-12-22T23:00:00+00:00",
            "initial_cash": "10000",
            "commission_rate": "0",
            "minimum_commission": "0",
            "stamp_tax_rate": "0",
            "transfer_fee_rate": "0",
            "slippage_bps": "0",
            "scenarios": [
                {
                    "name": "high-cost",
                    "commission_rate": "0.01",
                    "slippage_bps": "100",
                }
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["baseline"]["name"] == "base"
    assert payload["scenarios"][0]["name"] == "high-cost"
    assert Decimal(payload["scenarios"][0]["metrics"]["total_fees"]) > Decimal(
        payload["baseline"]["metrics"]["total_fees"]
    )
    assert Decimal(payload["scenarios"][0]["delta_total_return_pct"]) < 0
