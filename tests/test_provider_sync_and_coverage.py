from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agu.checkpoints import get_checkpoint
from agu.config import Settings
from agu.index_data import IndexBar
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.main import create_app
from agu.provider_sync import (
    detect_missing_daily_bar_ranges,
    repair_missing_daily_bars,
    sync_provider_daily_bars,
    sync_provider_index_bars,
    sync_provider_instruments,
    sync_provider_trading_calendar,
)
from agu.providers.base import ProviderTerms
from agu.quality import daily_bar_coverage_report
from agu.reference_data import (
    Instrument,
    TradingSession,
    import_instruments,
    import_trading_calendar,
)
from agu.storage import initialize_database


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


class _FakeProvider:
    def __init__(
        self,
        bars: dict[str, list[DailyBar]],
        *,
        index_bars: dict[str, list[IndexBar]] | None = None,
        enabled: bool = True,
        provider_id: str = "fqgate",
    ) -> None:
        self._bars = bars
        self._index_bars = index_bars or {}
        self.calls: list[tuple[date, date, tuple[str, ...]]] = []
        self.index_calls: list[tuple[date, date, tuple[str, ...]]] = []
        self.terms = ProviderTerms(
            provider_id=provider_id,
            display_name="Fake Provider",
            license_name="test",
            terms_url="https://example.com/terms",
            allowed_use="test",
            redistribution="none",
            reviewed_at=date(2026, 12, 26),
            enabled=enabled,
        )

    def fetch_daily_bars(
        self,
        start_date: date,
        end_date: date,
        instrument_ids: Sequence[str],
    ) -> Iterable[DailyBar]:
        self.calls.append((start_date, end_date, tuple(instrument_ids)))
        for inst_id in instrument_ids:
            for bar in self._bars.get(inst_id, []):
                t_date = (
                    date.fromisoformat(bar.trade_date)
                    if isinstance(bar.trade_date, str)
                    else bar.trade_date
                )
                if start_date <= t_date <= end_date:
                    yield bar

    def fetch_index_bars(
        self,
        start_date: date,
        end_date: date,
        index_ids: Sequence[str],
    ) -> Iterable[IndexBar]:
        self.index_calls.append((start_date, end_date, tuple(index_ids)))
        for idx_id in index_ids:
            for bar in self._index_bars.get(idx_id, []):
                t_date = (
                    date.fromisoformat(bar.trade_date)
                    if isinstance(bar.trade_date, str)
                    else bar.trade_date
                )
                if start_date <= t_date <= end_date:
                    yield bar

    def fetch_instrument_catalog(
        self,
        *,
        catalogs: Sequence[str] = ("mainland_stock", "beijing_stock"),
    ) -> Iterable[Instrument]:
        asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
        return [
            Instrument("600519.SH", "600519", "SH", "贵州茅台", "stock", "active", asof),
            Instrument("920566.BJ", "920566", "BJ", "梓橦宫", "stock", "active", asof),
        ]

    def fetch_trading_calendar(
        self,
        start_date: date,
        end_date: date,
        *,
        exchanges: Sequence[str] = ("SH", "SZ"),
    ) -> Iterable[TradingSession]:
        asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
        return [
            TradingSession(ex, start_date, True, None, asof)
            for ex in exchanges
        ]


def _bar(inst_id: str, trade_date: date, close: str, asof: datetime) -> DailyBar:
    return DailyBar(
        instrument_id=inst_id,
        trade_date=trade_date,
        open=Decimal(close),
        high=Decimal(close) + Decimal("0.5"),
        low=Decimal(close) - Decimal("0.5"),
        close=Decimal(close),
        volume=1000,
        turnover=Decimal("10000"),
        source_asof=asof,
    )


def test_incremental_sync_advances_checkpoints_and_rolls_back_on_error(tmp_path: Path) -> None:
    db = initialize_database(_make_settings(tmp_path))
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    try:
        provider = _FakeProvider(
            {
                "600519.SH": [
                    _bar("600519.SH", date(2026, 12, 16), "1500", asof),
                    _bar("600519.SH", date(2026, 12, 17), "1510", asof),
                ]
            }
        )
        first = sync_provider_daily_bars(
            db,
            provider,
            ["600519.SH"],
            start_date=date(2026, 12, 15),
            end_date=date(2026, 12, 18),
            batch_id_prefix="run1",
        )
        assert first.rows_ingested == 2
        assert first.synced_instruments == 1
        assert get_checkpoint(db, "fqgate", "daily_bars", "600519.SH") == "2026-12-17"

        # Second sync should ask only from 2026-12-18 onwards.
        second = sync_provider_daily_bars(
            db,
            provider,
            ["600519.SH"],
            start_date=date(2026, 12, 15),
            end_date=date(2026, 12, 18),
            batch_id_prefix="run2",
        )
        assert second.rows_ingested == 0
        assert second.empty_instruments == 1
        assert provider.calls[-1][0] == date(2026, 12, 18)

        # Invalid batch must roll back and NOT advance checkpoint.
        bad_provider = _FakeProvider(
            {
                "600519.SH": [
                    DailyBar(
                        instrument_id="600519.SH",
                        trade_date=date(2026, 12, 18),
                        open="10",
                        high="9",  # invalid: high < open
                        low="8",
                        close="10",
                        volume=100,
                        source_asof=asof,
                    )
                ]
            }
        )
        with pytest.raises(ValueError, match="high must be"):
            sync_provider_daily_bars(
                db,
                bad_provider,
                ["600519.SH"],
                start_date=date(2026, 12, 15),
                end_date=date(2026, 12, 18),
                batch_id_prefix="run-bad",
            )
        assert get_checkpoint(db, "fqgate", "daily_bars", "600519.SH") == "2026-12-17"

        # Disabled provider is rejected immediately.
        disabled = _FakeProvider({}, enabled=False)
        with pytest.raises(ValueError, match="enabled"):
            sync_provider_daily_bars(
                db,
                disabled,
                ["600519.SH"],
                start_date=date(2026, 12, 15),
                end_date=date(2026, 12, 18),
            )
    finally:
        db.close()


def test_incremental_index_sync_persists_versions_and_checkpoint(tmp_path: Path) -> None:
    db = initialize_database(_make_settings(tmp_path))
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    try:
        provider = _FakeProvider(
            {},
            index_bars={
                "000300.SH": [
                    IndexBar("000300.SH", date(2026, 12, 17), "3900", "3920", "3880", "3910", 1000,
                             "10000", asof),
                ]
            },
        )
        res = sync_provider_index_bars(
            db,
            provider,
            ["000300.SH"],
            start_date=date(2026, 12, 15),
            end_date=date(2026, 12, 18),
            batch_id_prefix="idx1",
        )
        assert res.rows_ingested == 1
        assert get_checkpoint(db, "fqgate", "index_daily_bars", "000300.SH") == "2026-12-17"
        assert db.execute("SELECT COUNT(*) FROM index_daily_bar_versions").fetchone()[0] == 1
    finally:
        db.close()


def test_sync_provider_instruments_and_trading_calendar(tmp_path: Path) -> None:
    db = initialize_database(_make_settings(tmp_path))
    try:
        provider = _FakeProvider({})
        inst_res = sync_provider_instruments(db, provider, batch_id_prefix="meta1")
        assert inst_res.rows_processed == 2
        assert db.execute("SELECT COUNT(*) FROM instrument_master").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM instrument_master_versions").fetchone()[0] == 2

        cal_res = sync_provider_trading_calendar(
            db,
            provider,
            start_date=date(2026, 12, 21),
            end_date=date(2026, 12, 21),
            exchanges=("SH", "SZ"),
            batch_id_prefix="meta1",
        )
        assert cal_res.rows_processed == 2
        assert db.execute("SELECT COUNT(*) FROM trade_calendar").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM trade_calendar_versions").fetchone()[0] == 2
    finally:
        db.close()


def test_gap_detection_repair_and_coverage_conflict_reporting(tmp_path: Path) -> None:
    db = initialize_database(_make_settings(tmp_path))
    asof = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
    try:
        import_instruments(
            db,
            [
                Instrument("600000.SH", "600000", "SH", "浦发银行", "stock", "active", asof),
                Instrument("000001.SZ", "000001", "SZ", "平安银行", "stock", "active", asof),
            ],
            source="ref",
            batch_id="ref-inst",
        )
        sessions = [date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18)]
        cal_rows = [
            TradingSession(exchange, d, True, None, asof)
            for exchange in ("SH", "SZ")
            for d in sessions
        ]
        import_trading_calendar(db, cal_rows, source="ref", batch_id="ref-cal")

        # Seed 600000.SH for 12-16 only, and introduce a same-timestamp conflict on 12-16.
        bar_asof = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
        ingest_daily_bars(
            db,
            [_bar("600000.SH", date(2026, 12, 16), "10.0", bar_asof)],
            source="fqgate",
            batch_id="seed-1",
        )
        ingest_daily_bars(
            db,
            [_bar("600000.SH", date(2026, 12, 16), "10.2", bar_asof)],
            source="fqgate",
            batch_id="seed-2",
        )

        # Provider can repair 12-17 for 600000.SH; 12-18 remains genuinely missing (suspended).
        provider = _FakeProvider(
            {"600000.SH": [_bar("600000.SH", date(2026, 12, 17), "10.5", bar_asof)]}
        )
        gaps = detect_missing_daily_bar_ranges(
            db,
            ["600000.SH", "000001.SZ"],
            source="fqgate",
            start_date=date(2026, 12, 16),
            end_date=date(2026, 12, 18),
        )
        assert len(gaps) == 2

        repair = repair_missing_daily_bars(
            db,
            provider,
            ["600000.SH", "000001.SZ"],
            start_date=date(2026, 12, 16),
            end_date=date(2026, 12, 18),
            batch_id_prefix="repair1",
        )
        assert repair.rows_repaired == 1
        assert repair.remaining_missing_sessions == 5

        report = daily_bar_coverage_report(
            db,
            source="fqgate",
            start_date=date(2026, 12, 16),
            end_date=date(2026, 12, 18),
            asof=datetime.now(UTC) + timedelta(minutes=1),
        )
        assert report.target_instruments == 2
        assert report.covered_instruments == 1
        assert report.instrument_coverage_pct == 50.0
        assert report.calendar_open_sessions == 3
        assert report.expected_instrument_sessions == 6
        assert report.observed_unambiguous_bars == 1
        assert report.missing_instrument_sessions == 5
        assert report.ambiguous_key_count == 1
        assert report.ambiguous_samples[0].instrument_id == "600000.SH"
        assert report.ambiguous_samples[0].variant_count == 2
    finally:
        db.close()


def test_api_endpoints_expose_fqgate_status_and_coverage_report(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = initialize_database(settings)
    db.close()
    client = TestClient(create_app(settings))

    status_resp = client.get("/api/v1/system/providers/fqgate")
    assert status_resp.status_code == 200
    status_payload = status_resp.json()
    assert status_payload["provider_id"] == "fqgate"
    assert status_payload["enabled"] is False
    assert status_payload["base_url"] == "http://127.0.0.1:17281"
    assert status_payload["health"] is None
    assert "FQGate" in status_payload["attribution"]

    cov_resp = client.get(
        "/api/v1/market-data/daily-bars/coverage",
        params={
            "source": "fqgate",
            "start_date": "2026-12-16",
            "end_date": "2026-12-18",
        },
    )
    assert cov_resp.status_code == 200
    cov_payload = cov_resp.json()
    assert cov_payload["source"] == "fqgate"
    assert cov_payload["expected_instrument_sessions"] is None
    assert cov_payload["ambiguous_key_count"] == 0

    naive_resp = client.get(
        "/api/v1/market-data/daily-bars/coverage",
        params={
            "source": "fqgate",
            "start_date": "2026-12-16",
            "end_date": "2026-12-18",
            "asof": "2026-12-26T00:00:00",
        },
    )
    assert naive_resp.status_code == 422
