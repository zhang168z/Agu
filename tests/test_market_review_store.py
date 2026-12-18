from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.api.market_data import (
    IndexRegimeResponse,
    MarketActivityResponse,
    MarketBreadthResponse,
    MarketDailyReviewResponse,
    MarketLimitLadderResponse,
    MarketLimitSummaryResponse,
    MarketRegimeResponse,
    TurnoverExpansionResponse,
)
from agu.config import Settings
from agu.main import create_app
from agu.market_review_store import (
    list_market_review_snapshots,
    persist_market_review_snapshot,
)
from agu.storage import initialize_database


def _report() -> MarketDailyReviewResponse:
    trade_date = date(2026, 12, 18)
    asof = datetime(2026, 12, 18, 15, 30, tzinfo=UTC)
    return MarketDailyReviewResponse(
        trade_date=trade_date,
        asof=asof,
        index=IndexRegimeResponse(
            index_id="000300.SH",
            requested_trade_date=trade_date,
            asof=asof,
            latest_trade_date=trade_date,
            observed_bars=100,
            latest_close=4000.0,
            return_5d_pct=1.2,
            return_20d_pct=2.3,
            sma20=3950.0,
            sma60=3900.0,
            annualized_volatility_20d_pct=18.0,
            max_drawdown_60d_pct=-4.0,
            trend_signal="bullish",
        ),
        breadth=MarketBreadthResponse(
            trade_date=trade_date,
            asof=asof,
            observed_count=100,
            advancers=60,
            decliners=35,
            unchanged=5,
            missing_previous_count=0,
            median_return_pct=0.4,
            advance_decline_ratio=1.71,
            advance_ratio_pct=60.0,
        ),
        activity=MarketActivityResponse(
            trade_date=trade_date,
            asof=asof,
            observed_instruments=100,
            turnover_coverage_count=98,
            turnover_coverage_pct=98.0,
            total_turnover=Decimal("800000000000"),
        ),
        turnover_expansion=TurnoverExpansionResponse(
            trade_date=trade_date,
            asof=asof,
            current_observed_instruments=100,
            matched_previous_bars=95,
            matched_turnover_instruments=94,
            turnover_coverage_pct=94.0,
            current_turnover=Decimal("800000000000"),
            previous_turnover=Decimal("750000000000"),
            expansion_pct=Decimal("6.67"),
        ),
        limits=MarketLimitSummaryResponse(
            trade_date=trade_date,
            asof=asof,
            observed_count=100,
            classified_count=98,
            unknown_count=2,
            limit_up_count=8,
            one_word_limit_up_count=2,
            touched_up_unsealed_count=3,
            limit_down_count=1,
            one_word_limit_down_count=0,
            touched_down_unsealed_count=0,
            coverage_pct=98.0,
        ),
        ladder=MarketLimitLadderResponse(
            trade_date=trade_date,
            asof=asof,
            lookback_sessions=20,
            classified_instruments=98,
            streak_known_count=96,
            streak_unknown_count=2,
            first_board_count=5,
            second_board_count=2,
            third_board_count=1,
            four_plus_board_count=0,
            max_known_board_height=3,
            promotion_sample_count=5,
            promoted_count=2,
            promotion_rate_pct=40.0,
            streak_coverage_pct=97.96,
        ),
        regime=MarketRegimeResponse(
            trade_date=trade_date,
            asof=asof,
            index_id="000300.SH",
            phase="risk_on",
            score=3,
            available_components=3,
            coverage_pct=100.0,
            index_trend_signal="bullish",
            advance_ratio_pct=60.0,
            limit_up_count=8,
            limit_down_count=1,
            limit_coverage_pct=98.0,
            component_scores={"index": 1, "breadth": 1, "limits": 1},
            explanation="fixture",
        ),
        warnings=[],
    )


def test_market_review_snapshots_are_immutable_and_idempotent(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    report = _report().model_dump(mode="json")
    try:
        first = persist_market_review_snapshot(connection, report)
        retry = persist_market_review_snapshot(connection, report)
        assert first.created is True
        assert retry.created is False
        assert retry.snapshot.snapshot_id == first.snapshot.snapshot_id

        changed = dict(report)
        changed["warnings"] = ["late component warning"]
        second = persist_market_review_snapshot(connection, changed)
        assert second.created is True
        assert second.snapshot.snapshot_id != first.snapshot.snapshot_id

        snapshots = list_market_review_snapshots(
            connection,
            start_date=date(2026, 12, 18),
            end_date=date(2026, 12, 18),
            index_id="000300.SH",
        )
        assert len(snapshots) == 2
        assert snapshots[0].source_timestamps["breadth"] == "2026-12-18T15:30:00+00:00"
    finally:
        connection.close()


def test_market_review_snapshot_api_persists_and_lists_report(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    initialize_database(settings).close()
    client = TestClient(create_app(settings))
    payload = _report().model_dump(mode="json")

    first = client.post("/api/v1/market-data/daily-review/snapshots", json=payload)
    assert first.status_code == 200
    assert first.json()["created"] is True

    retry = client.post("/api/v1/market-data/daily-review/snapshots", json=payload)
    assert retry.status_code == 200
    assert retry.json()["created"] is False

    listed = client.get(
        "/api/v1/market-data/daily-review/snapshots",
        params={"index_id": "000300.SH"},
    )
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["items"][0]["report"]["regime"]["phase"] == "risk_on"
