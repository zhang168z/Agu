from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_concurrent_api_reads_and_writes_do_not_500(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = initialize_database(settings)
    connection.close()

    client = TestClient(create_app(settings))
    asof = datetime(2026, 12, 20, 12, 0, tzinfo=UTC).isoformat()

    def call_summary(_i: int) -> int:
        return client.get("/api/v1/market-data/summary").status_code

    def call_create_strategy(i: int) -> int:
        return client.post(
            "/api/v1/strategies/versions",
            json={
                "strategy_id": "conc_strat",
                "strategy_name": "Concurrent Strategy",
                "hypothesis": f"hyp-{i}",
                "config": {"k": i},
                "code_hash": "a" * 64,
                "created_by": "tester",
            },
        ).status_code

    def call_daily_report(_i: int) -> int:
        return client.post(
            "/api/v1/research/daily-reports/generate",
            json={
                "trade_date": "2026-12-18",
                "asof": asof,
                "top_n": 1,
                "benchmark_index_id": "000300.SH",
            },
        ).status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(call_summary, i) for i in range(4)]
        futures += [pool.submit(call_create_strategy, i) for i in range(4)]
        futures += [pool.submit(call_daily_report, i) for i in range(4)]
        statuses = [f.result() for f in futures]

    assert all(code == 200 for code in statuses), statuses


def test_api_returns_503_when_external_process_holds_duckdb_lock(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = initialize_database(settings)
    connection.close()

    db_path = settings.data_dir / "agu.duckdb"
    holder_code = (
        "import duckdb, sys; "
        f"con = duckdb.connect({str(db_path)!r}); "
        "print('LOCKED', flush=True); "
        "sys.stdin.readline(); "
        "con.close()"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", holder_code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = proc.stdout.readline().strip() if proc.stdout else ""
        assert ready == "LOCKED", proc.stderr.read() if proc.stderr else ""

        client = TestClient(create_app(settings))
        resp = client.get("/api/v1/market-data/summary")
        assert resp.status_code == 503, resp.text
        assert "数据同步进行中，请稍后重试" in resp.json()["detail"]

        bt = client.post(
            "/api/v1/backtests/run",
            json={
                "instrument_ids": ["600000.SH"],
                "start_date": "2026-12-01",
                "end_date": "2026-12-10",
                "data_asof": "2026-12-10T12:00:00Z",
                "initial_cash": "100000",
                "commission_rate": "0.0003",
                "minimum_commission": "5",
                "stamp_tax_rate": "0.0005",
                "transfer_fee_rate": "0.00001",
                "slippage_bps": "10",
                "orders": [
                    {
                        "signal_date": "2026-12-01",
                        "execution_date": "2026-12-02",
                        "instrument_id": "600000.SH",
                        "side": "buy",
                        "quantity": 100,
                    }
                ],
            },
        )
        assert bt.status_code == 503, bt.text
    finally:
        if proc.stdin:
            proc.stdin.write("\n")
            proc.stdin.flush()
            proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
