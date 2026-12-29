"""End-to-end API smoke check matching frontend GET sequence in latest mode."""

from __future__ import annotations

import argparse
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.storage import open_database

_REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class SmokeResult:
    endpoint: str
    status_code: int
    detail: str
    passed: bool


def _pick_sample_instrument(settings: Settings) -> str:
    db_path = settings.data_dir / "agu.duckdb"
    if not db_path.is_file():
        return "600519.SH"
    conn = open_database(settings, read_only=True)
    try:
        row = conn.execute("SELECT instrument_id FROM daily_bars LIMIT 1").fetchone()
        return str(row[0]) if row else "600519.SH"
    finally:
        conn.close()


def run_smoke(settings: Settings) -> tuple[list[SmokeResult], dict[str, object]]:
    client = TestClient(create_app(settings))
    results: list[SmokeResult] = []
    asof = datetime.now(UTC).isoformat()

    def check_get(label: str, path: str, params: dict[str, object] | None = None, validator=None):
        resp = client.get(path, params=params)
        ok = resp.status_code == 200
        detail = ""
        payload = None
        if ok:
            try:
                payload = resp.json()
            except Exception as exc:  # pragma: no cover - defensive
                ok = False
                detail = f"invalid json: {exc}"
        else:
            detail = resp.text[:120].replace("\n", " ")

        if ok and validator is not None:
            v_ok, v_detail = validator(payload)
            ok = ok and v_ok
            detail = v_detail
        elif ok and not detail:
            detail = "ok"

        results.append(SmokeResult(label, resp.status_code, detail, ok))
        return payload

    check_get("GET /healthz", "/healthz")
    summary = check_get("GET /market-data/summary", "/api/v1/market-data/summary")
    summary_dict = summary if isinstance(summary, dict) else {}

    row_counts = summary_dict.get("row_counts") or {}
    has_bars = int(row_counts.get("daily_bars") or 0) > 0
    trade_date = (
        summary_dict.get("latest_trade_date")
        or summary_dict.get("daily_bars_end")
        or "2026-12-18"
    )
    coverage = summary_dict.get("instrument_coverage") or {}
    total_master = int(coverage.get("total_master_instruments") or 0)
    unknown_list = int(summary_dict.get("unknown_listing_date_count") or 0)
    cal_exchanges = summary_dict.get("calendar_exchanges") or []
    fin_sources = summary_dict.get("financial_sources") or []
    sample_inst = _pick_sample_instrument(settings)

    def _check_daily_review(p: dict) -> tuple[bool, str]:
        obs = int((p.get("breadth") or {}).get("observed_count") or 0)
        if has_bars and obs <= 0:
            return False, f"expected breadth.observed_count > 0, got {obs}"
        return True, f"observed={obs}"

    def _check_indices(p: dict) -> tuple[bool, str]:
        items = p.get("items") or []
        return True, f"indices={len(items)}"

    def _check_sentiment(p: dict) -> tuple[bool, str]:
        cnt = int(p.get("sessions_count") or 0)
        if has_bars and cnt <= 0:
            return False, f"expected sessions_count > 0, got {cnt}"
        return True, f"sessions={cnt}"

    def _check_screen(p: dict) -> tuple[bool, str]:
        obs = int(p.get("observed_instruments") or 0)
        should_have = has_bars and (total_master - unknown_list) > 0 and len(cal_exchanges) > 0
        if should_have and obs <= 0:
            return False, f"expected observed_instruments > 0, got {obs}"
        return True, f"observed={obs}"

    def _check_ta(p: dict) -> tuple[bool, str]:
        bars = int(p.get("observed_bars") or 0)
        if has_bars and bars <= 0:
            return False, f"expected observed_bars > 0 for {sample_inst}, got {bars}"
        return True, f"{sample_inst} bars={bars}"

    check_get(
        "GET /daily-review",
        "/api/v1/market-data/daily-review",
        {"index_id": "000001.SH", "trade_date": trade_date, "asof": asof},
        _check_daily_review,
    )
    check_get(
        "GET /sectors/rotation",
        "/api/v1/market-data/sectors/rotation",
        {"trade_date": trade_date, "asof": asof, "limit": 20, "sort_by": "return_5d_pct"},
        lambda p: (True, f"sectors={len(p.get('items') or [])}"),
    )
    check_get(
        "GET /indices/overview",
        "/api/v1/market-data/indices/overview",
        {"trade_date": trade_date, "asof": asof},
        _check_indices,
    )
    check_get(
        "GET /sentiment/trend",
        "/api/v1/market-data/sentiment/trend",
        {"trade_date": trade_date, "asof": asof, "lookback_sessions": 20},
        _check_sentiment,
    )
    check_get(
        "GET /screening/technical",
        "/api/v1/market-data/screening/technical",
        {
            "trade_date": trade_date,
            "asof": asof,
            "limit": 50,
            "lookback_sessions": 60,
            "allow_late_snapshot": "true",
        },
        _check_screen,
    )
    check_get(
        "GET /technical/analysis",
        "/api/v1/market-data/technical/analysis",
        {
            "instrument_id": sample_inst,
            "trade_date": trade_date,
            "asof": asof,
            "lookback_sessions": 60,
            "benchmark_index_id": "000300.SH",
        },
        _check_ta,
    )
    fin_params: dict[str, object] = {"instrument_id": sample_inst, "asof": asof}
    if len(fin_sources) > 1:
        fin_params["source"] = fin_sources[0]
    check_get(
        "GET /fundamentals/analysis/asof",
        "/api/v1/market-data/fundamentals/analysis/asof",
        fin_params,
        lambda p: (True, f"source={p.get('source')} reports={p.get('report_count')}"),
    )
    check_get("GET /patterns/samples", "/api/v1/patterns/samples", {"limit": 50})
    check_get("GET /paper-trading/accounts", "/api/v1/paper-trading/accounts")
    check_get("GET /research/daily-reports", "/api/v1/research/daily-reports")
    check_get("GET /workbench/health", "/api/v1/workbench/health")
    check_get("GET /workbench/watchlists", "/api/v1/workbench/watchlists")
    check_get("GET /workbench/playbooks", "/api/v1/workbench/playbooks", {"limit": 50})
    check_get("GET /workbench/sync/jobs", "/api/v1/workbench/sync/jobs", {"limit": 30})
    check_get("GET /workbench/journal/orders/tags", "/api/v1/workbench/journal/orders/tags")
    check_get("GET /workbench/journal/attribution", "/api/v1/workbench/journal/attribution")

    return results, summary_dict


def _print_table(results: list[SmokeResult]) -> None:
    print(f"{'Endpoint':<34} | {'Status':<6} | {'Result':<6} | Detail")
    print("-" * 92)
    for r in results:
        tag = "PASS" if r.passed else "FAIL"
        print(f"{r.endpoint:<34} | {r.status_code:<6} | {tag:<6} | {r.detail}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run read-only API smoke checks.")
    parser.add_argument(
        "--fixture",
        action="store_true",
        help="Run against realistic temp fixture.",
    )
    parser.add_argument("--data-dir", default=None, help="Override AGU_DATA_DIR.")
    args = parser.parse_args()

    if args.fixture:
        if str(_REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(_REPO_ROOT))
        from tests.fixtures.realistic_db import seed_realistic_db

        with tempfile.TemporaryDirectory(prefix="agu_smoke_") as tmp:
            seeded = seed_realistic_db(Path(tmp) / "data")
            settings = seeded["settings"]
            assert isinstance(settings, Settings)
            results, _summary = run_smoke(settings)
    elif args.data_dir:
        base = Settings.from_env()
        settings = Settings(
            data_dir=Path(args.data_dir).expanduser().resolve(),
            log_level=base.log_level,
            max_workers=base.max_workers,
            duckdb_memory_limit=base.duckdb_memory_limit,
            duckdb_threads=base.duckdb_threads,
            min_free_disk_gb=base.min_free_disk_gb,
        )
        results, _summary = run_smoke(settings)
    else:
        results, _summary = run_smoke(Settings.from_env())

    _print_table(results)
    failed = [r for r in results if not r.passed]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
