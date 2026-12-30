"""API tests for /api/v1/review/* endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.review_data import TencentQuote
from tests.test_review_engine import _seed_review_db


def test_review_api_daily_monitor_and_backtest(tmp_path: Path, monkeypatch) -> None:
    conn, days = _seed_review_db(tmp_path)
    conn.close()

    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    app = create_app(settings)
    client = TestClient(app)

    # Incomplete date -> 409
    r409 = client.get("/api/v1/review/daily", params={"trade_date": "2026-11-01"})
    assert r409.status_code == 409

    # Valid daily review -> 200
    r200 = client.get("/api/v1/review/daily", params={"trade_date": days[-1].isoformat()})
    assert r200.status_code == 200
    payload = r200.json()
    assert payload["dragons"][0]["instrument_id"] == "600001.SH"

    # Monitor with mocked Tencent quote
    def fake_quotes(ids):
        return [
            TencentQuote(
                instrument_id=iid,
                name="测试",
                price=13.5,
                prev_close=13.31,
                open_price=13.6,
                high=13.7,
                low=13.4,
                pct_change=1.43,
                turnover=5e8,
                turnover_rate=5.0,
                float_mv=30.0,
                total_mv=30.0,
                quote_time="20261230100000",
            )
            for iid in ids
        ]

    monkeypatch.setattr("agu.api.review.fetch_tencent_quotes", fake_quotes)
    monkeypatch.setattr(
        "agu.api.review.fetch_sina_live_concepts",
        lambda: [
            {
                "sector_id": "SINA_AI",
                "sector_name": "人工智能",
                "pct_change": 3.5,
                "turnover_yi": 120.0,
                "leader_id": "600001.SH",
                "leader_name": "龙头A",
                "leader_pct": 10.0,
                "live_rank": 1,
            },
            {
                "sector_id": "SINA_TMP",
                "sector_name": "突发冷门",
                "pct_change": 2.1,
                "turnover_yi": 12.0,
                "leader_id": "600005.SH",
                "leader_name": "非主线F",
                "leader_pct": 5.0,
                "live_rank": 2,
            },
        ],
    )
    rmon = client.get("/api/v1/review/monitor", params={"trade_date": days[-1].isoformat()})
    assert rmon.status_code == 200
    mon_data = rmon.json()
    assert mon_data["items"]
    verdicts = {t["sector_name"]: t["verdict"] for t in mon_data["live_themes"]}
    assert verdicts["人工智能"] == "主线延续"
    assert "一日游" in verdicts["突发冷门"]

    # Intraday minute endpoint
    monkeypatch.setattr(
        "agu.api.review.fetch_tencent_intraday_minute",
        lambda iid: {
            "instrument_id": iid,
            "name": "龙头A",
            "trade_date": "20261230",
            "prev_close": 10.0,
            "points": [
                {
                    "time": "09:30",
                    "price": 10.1,
                    "vwap": 10.1,
                    "volume_lots": 100,
                    "pct_change": 1.0,
                }
            ],
        },
    )
    rmin = client.get("/api/v1/review/intraday/600001.SH")
    assert rmin.status_code == 200
    assert rmin.json()["points"][0]["time"] == "09:30"

    # Fast sync endpoint
    monkeypatch.setattr(
        "agu.api.review.sync_tencent_daily_snapshot_bars",
        lambda _conn, trade_date=None: {
            "trade_date": days[-1].isoformat(),
            "bars_saved": 6,
            "indices_saved": 0,
            "snapshots_saved": 6,
            "is_intraday_partial": False,
        },
    )
    monkeypatch.setattr(
        "agu.api.review.sync_limit_pools",
        lambda _conn, _d: {"saved": 3},
    )
    rsync = client.post("/api/v1/review/sync", json={})
    assert rsync.status_code == 200
    assert rsync.json()["bars_saved"] == 6
    assert rsync.json()["limit_pool_saved"] == 3

    # Backtest comparison
    rbt = client.post(
        "/api/v1/review/backtest",
        json={
            "start_date": days[0].isoformat(),
            "end_date": days[-1].isoformat(),
            "strategies": ["A", "B", "C"],
            "initial_cash": 100000,
        },
    )
    assert rbt.status_code == 200
    assert [r["id"] for r in rbt.json()["results"]] == ["A", "B", "C"]
