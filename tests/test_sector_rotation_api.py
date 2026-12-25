from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.sector_data import (
    Sector,
    SectorBar,
    SectorMembership,
    import_sector_bars,
    import_sector_memberships,
    import_sectors,
)
from agu.storage import initialize_database


def test_sector_rotation_uses_point_in_time_bars_and_effective_membership(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        asof = datetime.now(UTC) + timedelta(minutes=1)
        import_sectors(
            db,
            [Sector("BANK", "银行", "industry", asof), Sector("TECH", "科技", "concept", asof)],
            source="fixture",
            batch_id="sectors",
        )
        import_sector_memberships(
            db,
            [
                SectorMembership("BANK", "600000.SH", date(2026, 1, 1), None, asof),
                SectorMembership("BANK", "601398.SH", date(2026, 1, 1), None, asof),
                SectorMembership("TECH", "300750.SZ", date(2026, 1, 1), None, asof),
            ],
            source="fixture",
            batch_id="members",
        )
        start = date(2026, 11, 1)
        bars = []
        for sector_id, base, step in (("BANK", 100, 1), ("TECH", 100, 2)):
            bars.extend(
                SectorBar(
                    sector_id, start + timedelta(days=offset),
                    base + offset * step, base + offset * step + 1,
                    base + offset * step - 1, base + offset * step,
                    1000, "1000000", asof,
                )
                for offset in range(21)
            )
        import_sector_bars(
            db, bars, source="fixture", batch_id="sector-bars", batch_size=10
        )
        import_sector_bars(
            db,
            [SectorBar("TECH", date(2026, 11, 21), 500, 501, 499, 500, 1, "1",
                       asof + timedelta(minutes=1))],
            source="fixture",
            batch_id="future-sector-bar",
        )
        assert db.execute("SELECT COUNT(*) FROM sector_master_versions").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM sector_membership_versions").fetchone()[0] == 3
        assert db.execute(
            "SELECT COUNT(*) FROM sector_daily_bar_versions"
        ).fetchone()[0] == len(bars) + 1
    finally:
        db.close()

    response = TestClient(create_app(settings)).get(
        "/api/v1/market-data/sectors/rotation",
        params={"trade_date": "2026-11-21", "asof": asof.isoformat()},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["sector_id"] for item in items] == ["TECH", "BANK"]
    assert items[0]["return_5d_pct"] > items[1]["return_5d_pct"]
    assert items[1]["member_count"] == 2
    # The earlier revision for 2026-11-21 remains visible at this cutoff.
    assert items[0]["latest_trade_date"] == "2026-11-21"
    assert items[0]["latest_close"] != "500.000000"


def test_sector_membership_rejects_invalid_effective_range(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        import pytest

        with pytest.raises(ValueError, match="effective_to"):
            import_sector_memberships(
                db,
                [SectorMembership("BANK", "600000.SH", date(2026, 2, 1), date(2026, 1, 1))],
                source="fixture",
                batch_id="bad-membership",
            )
        assert db.execute(
            "SELECT status FROM data_batches WHERE batch_id='bad-membership'"
        ).fetchone()[0] == "failed"
    finally:
        db.close()



def test_sector_rotation_excludes_late_ingested_historical_rows(tmp_path: Path):
    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    db = initialize_database(settings)
    try:
        source_asof = datetime.now(UTC) - timedelta(days=2)
        import_sectors(
            db,
            [Sector("LATE", "迟到行业", "industry", source_asof)],
            source="fixture",
            batch_id="late-sector",
        )
        import_sector_memberships(
            db,
            [SectorMembership("LATE", "600000.SH", date(2026, 1, 1), None, source_asof)],
            source="fixture",
            batch_id="late-membership",
        )
        import_sector_bars(
            db,
            [SectorBar("LATE", date(2026, 12, 20), 10, 11, 9, 10, 100,
                       "1000", source_asof)],
            source="fixture",
            batch_id="late-sector-bars",
        )
    finally:
        db.close()

    cutoff = datetime.now(UTC) - timedelta(minutes=1)
    response = TestClient(create_app(settings)).get(
        "/api/v1/market-data/sectors/rotation",
        params={"trade_date": "2026-12-20", "asof": cutoff.isoformat()},
    )
    assert response.status_code == 200
    assert response.json()["items"] == []
