from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.pattern_learning import scan_market_by_pattern_preferences
from agu.pattern_samples import create_chart_sample
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_pattern_preference_scan_ranks_preferred_over_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    start = date(2026, 11, 1)
    sessions = [start + timedelta(days=i) for i in range(25)]
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    query_asof = datetime.now(UTC) + timedelta(minutes=1)
    try:
        import_instruments(
            db,
            [
                Instrument("600001.SH", "600001", "SH", "UpStock", "stock", "active", asof),
                Instrument("600002.SH", "600002", "SH", "DownStock", "stock", "active", asof),
            ],
            source="fqgate",
            batch_id="inst1",
        )
        import_trading_calendar(
            db,
            [
                TradingSession("SH", d, True, sessions[i - 1] if i > 0 else None, asof)
                for i, d in enumerate(sessions)
            ],
            source="fqgate",
            batch_id="cal1",
        )
        bars: list[DailyBar] = []
        for i, d in enumerate(sessions):
            up = 10.0 * (1.02 ** i)
            dn = 20.0 * (0.98 ** i)
            bars.append(
                DailyBar("600001.SH", d, Decimal(f"{up * 0.995:.4f}"), Decimal(f"{up * 1.01:.4f}"),
                         Decimal(f"{up * 0.99:.4f}"), Decimal(f"{up:.4f}"), 1000, Decimal("10000"),
                         asof)
            )
            bars.append(
                DailyBar("600002.SH", d, Decimal(f"{dn * 1.005:.4f}"), Decimal(f"{dn * 1.01:.4f}"),
                         Decimal(f"{dn * 0.99:.4f}"), Decimal(f"{dn:.4f}"), 1000, Decimal("10000"),
                         asof)
            )
        ingest_daily_bars(db, bars, source="fqgate", batch_id="bars1")

        # Empty preferred samples should return gracefully
        empty = scan_market_by_pattern_preferences(
            db, trade_date=sessions[-1], asof=query_asof
        )
        assert empty.matches == ()
        assert "no_usable_preferred_samples_with_ohlcv" in empty.warnings

        # Add one preferred (up), one rejected (down), and one unusable image-only sample
        create_chart_sample(
            db,
            sample_id="pref-1",
            instrument_id="600001.SH",
            trade_date=sessions[-1],
            timeframe="daily",
            label="preferred",
            original_filename="up.png",
            content_type="image/png",
            image_relpath="chart_samples/pref-1.png",
            image_sha256="a" * 64,
            file_size_bytes=100,
            notes=None,
            tags=(),
        )
        create_chart_sample(
            db,
            sample_id="rej-1",
            instrument_id="600002.SH",
            trade_date=sessions[-1],
            timeframe="daily",
            label="rejected",
            original_filename="dn.png",
            content_type="image/png",
            image_relpath="chart_samples/rej-1.png",
            image_sha256="b" * 64,
            file_size_bytes=100,
            notes=None,
            tags=(),
        )
        create_chart_sample(
            db,
            sample_id="img-only",
            instrument_id=None,
            trade_date=None,
            timeframe="daily",
            label="preferred",
            original_filename="misc.png",
            content_type="image/png",
            image_relpath="chart_samples/img-only.png",
            image_sha256="c" * 64,
            file_size_bytes=100,
            notes=None,
            tags=(),
        )

        result = scan_market_by_pattern_preferences(
            db, trade_date=sessions[-1], asof=query_asof, limit=10
        )
        assert result.profile.usable_preferred_signatures == 1
        assert result.profile.usable_rejected_signatures == 1
        assert "img-only" in result.profile.unusable_sample_ids
        assert result.candidates_scanned == 2
        assert result.matches[0].instrument_id == "600001.SH"
        assert result.matches[0].preference_score > result.matches[1].preference_score
    finally:
        db.close()

    client = TestClient(create_app(settings))
    resp = client.get(
        "/api/v1/patterns/preference-scan",
        params={"trade_date": sessions[-1].isoformat(), "asof": query_asof.isoformat()},
    )
    assert resp.status_code == 200
    assert resp.json()["matches"][0]["instrument_id"] == "600001.SH"

    bad = client.get(
        "/api/v1/patterns/preference-scan",
        params={"trade_date": sessions[-1].isoformat(), "asof": "2026-12-20T09:00:00"},
    )
    assert bad.status_code == 422
