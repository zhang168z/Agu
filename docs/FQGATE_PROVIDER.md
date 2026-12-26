# FQGate Local V2 Provider Guide

Agu integrates with a user-operated local **FQGate (`>= 2.0.0`)** gateway over its loopback HTTP V2 API (`http://127.0.0.1:17281`). Agu does **not** bundle `FQGate.exe` or copy `FQGate-agent` AGPL source code.

## Governance and safety boundaries

- **Disabled by default**: `AGU_FQGATE_ENABLED` defaults to `false`. Data-collection calls fail closed until explicitly opted in.
- **Loopback only**: Only `http://127.0.0.1`, `http://localhost`, or `http://[::1]` URLs without embedded credentials are accepted. System HTTP proxies are bypassed for loopback requests.
- **Raw unadjusted OHLCV only**: Bar queries always send `"adjustment": "none"`. Agu does **not** register any `verified` adjustment convention for `fqgate` and does not compute adjusted prices from FQGate factors.
- **Honest timestamps**: `source_asof` is set to the UTC time the HTTP response was received (or an explicit timezone-aware publication timestamp returned by the payload). It is never backdated to `trade_date`.
- **Attribution**: CLI/API outputs include the upstream attribution notice:
  `数据来自“[FQGate-免费本地同花顺数据源](https://github.com/fqgate/FQGate-agent)”`

## Binary freshness note

FQGate desktop builds expire **30 days after build date**. If `FQGate.exe` exits on startup or `127.0.0.1:17281` is unreachable, download the latest `windows-x64.zip` from [fqgate/FQGate-agent Releases](https://github.com/fqgate/FQGate-agent/releases) or [fqgate/FQGate-releases](https://github.com/fqgate/FQGate-releases), verify the `.sha256` checksum, start `FQGate.exe`, and confirm data connectivity inside the app before running sync commands.

## Windows PowerShell workflows

Probe local gateway health (works before `.env` or DuckDB initialization):

```powershell
.\scripts\Sync-Fqgate.ps1 -CheckHealth
```

Probe health and run a quote smoke test (explicit opt-in):

```powershell
.\scripts\Sync-Fqgate.ps1 -CheckHealth -EnableFqgate -Quote "600519.SH,000001.SZ"
```

After `scripts/Initialize-Storage.ps1` has created `agu.duckdb` (and while Agu API port `8000` is stopped to avoid DuckDB locks), sync a small stock & index sample:

```powershell
.\scripts\Sync-Fqgate.ps1 -EnableFqgate `
  -Instruments "600519.SH,600000.SH,000001.SZ" `
  -Indices "000001.SH,000300.SH,399001.SZ,399006.SZ" `
  -StartDate "2026-11-01" `
  -EndDate "2026-12-26" `
  -RepairGaps `
  -CoverageReport
```

Subsequent runs reuse `provider_checkpoints` so only sessions after each instrument's maximum ingested `trade_date` are requested. Checkpoints never advance when an ingestion batch fails and rolls back.

## Read-only API inspection

- `GET /api/v1/system/providers/fqgate?probe=true`: returns provider terms, enablement state, attribution, and optional live loopback health probe.
- `GET /api/v1/market-data/daily-bars/coverage?source=fqgate&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`: reports instrument coverage, open-session coverage (when master and calendar tables are populated), and same-timestamp payload conflicts.
