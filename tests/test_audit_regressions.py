from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agu.adjustments import AdjustmentFactorVersion, apply_forward_adjustment_asof
from agu.config import Settings
from agu.execution import (
    DailyExecutionBar,
    ExecutionCostConfig,
    ExecutionStatus,
    OrderRequest,
    OrderSide,
    PortfolioLedger,
    PositionLot,
)
from agu.free_data_importers import _exchange_for_symbol as importer_exchange
from agu.free_data_importers import sync_baostock_adjustment_factors
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.llm_magpie import (
    MagpieApiError,
    MagpieHttpResponse,
    MagpieSettings,
    list_magpie_models,
    normalize_magpie_base_url,
    run_magpie_review,
)
from agu.main import create_app
from agu.price_limits import LimitState, PriceLimitRule, observe_daily_limit
from agu.review_data import _exchange_for_symbol as review_exchange
from agu.storage import initialize_database


def test_bse_920_prefix_maps_to_bj() -> None:
    assert importer_exchange("920566") == "BJ"
    assert review_exchange("920566") == "BJ"
    assert importer_exchange("900901") == "SH"
    assert review_exchange("900901") == "SH"


def test_sky_to_floor_limit_down_takes_priority() -> None:
    rule = PriceLimitRule(
        "SH", "MAIN", "NORMAL", date(2023, 4, 10), None,
        Decimal("0.10"), 5, Decimal("0.01"), "test",
        datetime(2023, 4, 10, 0, 0, tzinfo=UTC),
    )
    obs = observe_daily_limit(
        rule,
        trade_date=date(2026, 12, 18),
        listing_session=100,
        previous_close=Decimal("10.00"),
        open_price=Decimal("11.00"),
        high=Decimal("11.00"),
        low=Decimal("9.00"),
        close=Decimal("9.00"),
    )
    assert obs.state == LimitState.LIMIT_DOWN


def test_execution_allows_selling_at_limit_up_and_blocks_buying() -> None:
    costs = ExecutionCostConfig(
        commission_rate=Decimal("0.0003"),
        minimum_commission=Decimal("5"),
        stamp_tax_rate=Decimal("0.0005"),
        transfer_fee_rate=Decimal("0.00001"),
        slippage_bps=Decimal("0"),
    )
    bar = DailyExecutionBar(
        instrument_id="600000.SH",
        trade_date=date(2026, 12, 18),
        open_price=Decimal("11.00"),
        high=Decimal("11.00"),
        low=Decimal("11.00"),
        close=Decimal("11.00"),
        volume=10000,
        tick_size=Decimal("0.01"),
        limit_state=LimitState.ONE_WORD_LIMIT_UP,
        upper_limit=Decimal("11.00"),
        lower_limit=Decimal("9.00"),
    )
    ledger = PortfolioLedger(
        cash=Decimal("100000"),
        lots=[PositionLot("600000.SH", date(2026, 12, 17), 100, Decimal("10.00"))],
    )
    buy_res = ledger.apply_order(
        OrderRequest("600000.SH", date(2026, 12, 18), OrderSide.BUY, 100), bar, costs
    )
    assert buy_res.status == ExecutionStatus.UNFILLED

    sell_res = ledger.apply_order(
        OrderRequest("600000.SH", date(2026, 12, 18), OrderSide.SELL, 100), bar, costs
    )
    assert sell_res.status == ExecutionStatus.FILLED


def test_magpie_disabled_and_ssrf_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGU_MAGPIE_ENABLED", "false")
    monkeypatch.setenv("AGU_MAGPIE_API_KEY", "secret-token")
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    conn.close()

    client = TestClient(create_app(settings))
    resp = client.post(
        "/api/v1/research/magpie/review",
        json={
            "trade_date": "2026-12-18",
            "asof": "2026-12-18T12:00:00Z",
            "base_url": "http://example.com/v1",
        },
    )
    assert resp.status_code == 409

    with pytest.raises(ValueError, match="loopback"):
        normalize_magpie_base_url("http://example.com/v1", allow_remote=False)

    with pytest.raises(MagpieApiError):
        list_magpie_models(
            MagpieSettings(enabled=True, base_url="http://127.0.0.1:3425/v1"),
            transport=lambda _req: MagpieHttpResponse(status_code=200, body='{"data": null}'),
        )


def test_magpie_rejects_empty_content(tmp_path: Path) -> None:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    try:
        with pytest.raises(MagpieApiError, match="empty"):
            run_magpie_review(
                conn,
                settings,
                MagpieSettings(enabled=True, default_model="m1"),
                trade_date=date(2026, 12, 18),
                asof=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
                transport=lambda _req: MagpieHttpResponse(
                    status_code=200,
                    body='{"choices":[{"message":{"content":null}}]}',
                ),
            )
    finally:
        conn.close()


def test_baostock_adjust_factor_sync_and_asof_forward_adjust(tmp_path: Path) -> None:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    try:
        def fake_fetcher(_ids, _start, _end):
            return (
                {
                    "600000.SH": [
                        {"dividOperateDate": "2026-06-01", "backAdjustFactor": "1.0"},
                        {"dividOperateDate": "2026-07-01", "backAdjustFactor": "2.0"},
                    ]
                },
                [],
            )

        res = sync_baostock_adjustment_factors(
            conn,
            settings,
            ["600000.SH"],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            fetcher=fake_fetcher,
        )
        assert res["factors_imported"] == 2
        count = conn.execute("SELECT COUNT(*) FROM adjustment_factor_versions").fetchone()[0]
        assert count == 2
    finally:
        conn.close()

    now = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)
    f1 = AdjustmentFactorVersion("600000.SH", date(2026, 6, 1), Decimal("1.0"), "bs", now, now, "a")
    f2 = AdjustmentFactorVersion("600000.SH", date(2026, 7, 1), Decimal("2.0"), "bs", now, now, "b")
    adjusted = apply_forward_adjustment_asof(
        [(date(2026, 6, 15), 20.0, 20.0, 20.0, 20.0), (date(2026, 7, 2), 10.0, 10.0, 10.0, 10.0)],
        [f1, f2],
    )
    assert adjusted[0][4] == pytest.approx(10.0)
    assert adjusted[1][4] == pytest.approx(10.0)


def test_failed_batch_id_can_be_retried(tmp_path: Path) -> None:
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    try:
        conn.execute(
            """
            INSERT INTO data_batches (batch_id, dataset, source, status, started_at)
            VALUES ('retry-b1', 'daily_bars', 'test', 'failed', CURRENT_TIMESTAMP)
            """
        )
        bar = DailyBar(
            instrument_id="600000.SH",
            trade_date=date(2026, 12, 18),
            open=Decimal("10"),
            high=Decimal("11"),
            low=Decimal("9.5"),
            close=Decimal("10.5"),
            volume=1000,
            turnover=Decimal("10500"),
            source_asof=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
        )
        res = ingest_daily_bars(conn, [bar], source="test", batch_id="retry-b1")
        assert res.rows_processed == 1
        status = conn.execute(
            "SELECT status FROM data_batches WHERE batch_id = 'retry-b1'"
        ).fetchone()[0]
        assert status == "succeeded"
    finally:
        conn.close()
