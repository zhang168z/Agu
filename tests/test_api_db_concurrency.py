from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.storage import initialize_database

# Minimal valid 1x1 PNG bytes
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_concurrent_api_reads_and_writes_do_not_500(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = initialize_database(settings)
    connection.close()

    client = TestClient(create_app(settings))
    upload = client.post(
        "/api/v1/patterns/samples",
        files={"file": ("sample.png", _TINY_PNG, "image/png")},
        data={"label": "preferred"},
    )
    assert upload.status_code == 201, upload.text
    sample_id = upload.json()["sample_id"]

    def call_summary(_i: int) -> int:
        return client.get("/api/v1/market-data/summary").status_code

    def call_create_account(i: int) -> int:
        return client.post(
            "/api/v1/paper-trading/accounts",
            json={"name": f"acct-{i}", "initial_cash": "100000"},
        ).status_code

    def call_patch_sample(i: int) -> int:
        label = "preferred" if i % 2 == 0 else "neutral"
        return client.patch(
            f"/api/v1/patterns/samples/{sample_id}",
            json={"label": label},
        ).status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(call_summary, i) for i in range(8)]
        futures += [pool.submit(call_create_account, i) for i in range(4)]
        futures += [pool.submit(call_patch_sample, i) for i in range(4)]
        statuses = [f.result() for f in futures]

    assert all(code in {200, 201} for code in statuses), statuses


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
