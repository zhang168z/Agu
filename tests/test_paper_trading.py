from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.paper_trading import (
    create_paper_account,
    get_paper_account_summary,
    submit_paper_order,
)
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_paper_trading_t_plus_1_risk_caps_and_pnl(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    try:
        acc = create_paper_account(
            db,
            name="SimMain",
            initial_cash=Decimal("100000"),
            max_single_position_pct=Decimal("0.30"),
            max_total_exposure_pct=Decimal("0.90"),
        )
        # Odd-lot buy rejected
        odd = submit_paper_order(
            db,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 21),
            instrument_id="600519.SH",
            side="buy",
            quantity=150,
            price=Decimal("100"),
        )
        assert odd.status == "rejected"
        assert odd.reason == "buy_quantity_must_be_multiple_of_100"

        # Exceeds 30% single-position cap
        too_big = submit_paper_order(
            db,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 21),
            instrument_id="600519.SH",
            side="buy",
            quantity=400,
            price=Decimal("100"),
        )
        assert too_big.status == "rejected"
        assert too_big.reason == "max_single_position_exceeded"

        # Valid buy 200 @ 100 = 20,000
        buy = submit_paper_order(
            db,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 21),
            instrument_id="600519.SH",
            side="buy",
            quantity=200,
            price=Decimal("100"),
        )
        assert buy.status == "filled"
        assert buy.commission == Decimal("6.00")
        assert buy.stamp_tax == Decimal("0.00")

        # Same-day sell rejected by T+1
        t0_sell = submit_paper_order(
            db,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 21),
            instrument_id="600519.SH",
            side="sell",
            quantity=100,
            price=Decimal("110"),
        )
        assert t0_sell.status == "rejected"
        assert t0_sell.reason == "t_plus_1_sell_restriction"

        # Mark-to-market using latest daily_bar
        ingest_daily_bars(
            db,
            [
                DailyBar(
                    "600519.SH",
                    date(2026, 12, 22),
                    Decimal("108"),
                    Decimal("112"),
                    Decimal("107"),
                    Decimal("110"),
                    1000,
                    Decimal("110000"),
                    datetime(2026, 12, 22, 8, 0, tzinfo=UTC),
                )
            ],
            source="fqgate",
            batch_id="mtm1",
        )
        summary = get_paper_account_summary(db, acc.account_id)
        assert summary.market_value == Decimal("22000.00")
        assert summary.positions[0].price_source == "daily_bars_latest"
        assert summary.filled_orders == 1
        assert summary.rejected_orders == 3

        # Next-day sell fills with stamp tax and positive realized PnL
        sell = submit_paper_order(
            db,
            account_id=acc.account_id,
            trade_date=date(2026, 12, 22),
            instrument_id="600519.SH",
            side="sell",
            quantity=200,
            price=Decimal("110"),
        )
        assert sell.status == "filled"
        assert sell.stamp_tax == Decimal("11.00")
        assert sell.realized_pnl is not None and sell.realized_pnl > 0
    finally:
        db.close()

    client = TestClient(create_app(settings))
    assert client.get("/api/v1/paper-trading/accounts").status_code == 200
    assert client.get("/api/v1/paper-trading/accounts/missing").status_code == 404
    created = client.post(
        "/api/v1/paper-trading/accounts",
        json={"name": "ApiAcc", "initial_cash": "500000"},
    )
    assert created.status_code == 200
    acc_id = created.json()["account_id"]
    assert client.get(f"/api/v1/paper-trading/accounts/{acc_id}").status_code == 200

    # STAR market 200-share minimum initial buy
    star_reject = client.post(
        f"/api/v1/paper-trading/accounts/{acc_id}/orders",
        json={
            "trade_date": "2026-12-21",
            "instrument_id": "688981.SH",
            "side": "buy",
            "quantity": 100,
            "price": "50",
        },
    )
    assert star_reject.status_code == 200
    assert star_reject.json()["status"] == "rejected"
    assert star_reject.json()["reason"] == "star_market_min_200_shares"

    # Lot-level FIFO T+1: buy 200 on D1, buy 100 on D2, sell 200 on D2 succeeds
    b1 = client.post(
        f"/api/v1/paper-trading/accounts/{acc_id}/orders",
        json={
            "trade_date": "2026-12-21",
            "instrument_id": "600000.SH",
            "side": "buy",
            "quantity": 200,
            "price": "10",
        },
    )
    assert b1.json()["status"] == "filled"
    b2 = client.post(
        f"/api/v1/paper-trading/accounts/{acc_id}/orders",
        json={
            "trade_date": "2026-12-22",
            "instrument_id": "600000.SH",
            "side": "buy",
            "quantity": 100,
            "price": "11",
        },
    )
    assert b2.json()["status"] == "filled"
    # Can sell old 200 shares on D2 (doing T)
    s_old = client.post(
        f"/api/v1/paper-trading/accounts/{acc_id}/orders",
        json={
            "trade_date": "2026-12-22",
            "instrument_id": "600000.SH",
            "side": "sell",
            "quantity": 200,
            "price": "11.5",
        },
    )
    assert s_old.json()["status"] == "filled"
    # Cannot sell the newly bought 100 shares on D2
    s_new = client.post(
        f"/api/v1/paper-trading/accounts/{acc_id}/orders",
        json={
            "trade_date": "2026-12-22",
            "instrument_id": "600000.SH",
            "side": "sell",
            "quantity": 100,
            "price": "11.5",
        },
    )
    assert s_new.json()["status"] == "rejected"
    assert s_new.json()["reason"] == "t_plus_1_sell_restriction"

    # R-multiple position size calculator
    ps = client.post(
        "/api/v1/paper-trading/position-size",
        json={
            "instrument_id": "600519.SH",
            "total_equity": "1000000",
            "risk_pct": "0.01",
            "entry_price": "100",
            "stop_loss_price": "95",
            "target_price": "115",
            "max_single_position_pct": "0.25",
        },
    )
    assert ps.status_code == 200
    plan = ps.json()
    assert plan["risk_budget"] == "10000.00"
    assert plan["recommended_shares"] == 2000
    assert plan["reward_risk_ratio"] == "3.00"
    assert plan["estimated_max_loss"] == "10000.00"
