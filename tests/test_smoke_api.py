from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from agu.config import Settings

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_smoke_api_passes_on_realistic_fixture(tmp_path: Path) -> None:
    smoke_mod = _load_module("agu_smoke_api", _REPO_ROOT / "scripts" / "smoke_api.py")
    fixture_mod = _load_module(
        "agu_realistic_db",
        _REPO_ROOT / "tests" / "fixtures" / "realistic_db.py",
    )

    seeded = fixture_mod.seed_realistic_db(tmp_path / "data")
    settings = seeded["settings"]
    assert isinstance(settings, Settings)

    results, summary = smoke_mod.run_smoke(settings)
    failures = [r for r in results if not r.passed]
    assert not failures, f"Smoke failures: {failures}"

    coverage = summary["instrument_coverage"]
    assert isinstance(coverage, dict)
    assert coverage["is_sample_pool"] is True
    assert coverage["covered_daily_bar_instruments"] == 60
    assert coverage["total_master_instruments"] == 400
    assert summary["unknown_listing_date_count"] == 5
    assert summary["calendar_exchanges"] == ["SH", "SZ"]
    assert summary["financial_sources"] == ["baostock"]
