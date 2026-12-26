# Windows 10 Local Deployment

This is the supported local installation path for the Windows 10 x64 target. The scripts keep the DuckDB data directory off the system drive, cap the default DuckDB memory limit and worker threads, and never initialize or import data automatically.

## Prerequisites

- Windows PowerShell 5.1 or PowerShell 7.
- Python 3.13 x64 available through either the Windows `py` launcher or `uv` (an existing 64-bit Python 3.12+ `.venv` is also reused directly).
- Node.js 22 LTS or newer, including npm.
- At least 5 GB free on the code/repository volume.
- At least 10 GB free on the selected non-system data volume. Additional room is required for historical data and backups.

The application itself supports Python 3.12+, but the Windows installer uses Python 3.13 to match the tested deployment target. A locally hosted LLM or discrete GPU is not required.

## Install

Clone/download the repository to a code volume, open PowerShell in its root, then run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\Install-Local.ps1 -DataDirectory "D:\AguData"
```

Replace `D:\AguData` with an absolute path on a non-system volume that has sufficient free space. The installer:

1. Checks the code and data volume free-space reserves.
2. Creates or validates `.venv` using Python 3.13.
3. Installs the Python application and runtime dependencies.
4. Writes `.env` with the selected data directory, one worker, two DuckDB threads, and a 3 GB DuckDB memory limit.
5. Builds the React dashboard.

If the repository is on C:, the code volume must still have at least 5 GB free. Persistent DuckDB data and backups must remain on a non-system drive. The installer does not create the database.

## Start and initialize

Start the local API and dashboard:

```powershell
.\scripts\Start-Local.ps1
```

Keep this PowerShell window open. The service binds to `127.0.0.1:8000` only.

In a second PowerShell window, run the health and storage check:

```powershell
.\scripts\Check-Local.ps1
```

Review the database path and free-space reserve. Only when the path is correct, run the explicit initialization prompt:

```powershell
.\scripts\Initialize-Storage.ps1
```

The script requires you to type `INITIALIZE`. This creates the empty schema only; it does not download or import market data. After initialization, `Check-Local.ps1` recognizes the existing database and does not ask to initialize again.

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). Do not expose the unauthenticated local administration API to a LAN or public network.

## Import daily bars

After storage is initialized, stop Agu and import a provider-exported CSV or Parquet file:

```powershell
.\scripts\Import-Daily-Bars.ps1 `
  -FilePath "E:\MarketData\daily_bars.parquet" `
  -Source "provider-name" `
  -BatchId "provider-daily-20261218-v1" `
  -BatchSize 5000
```

The daily-bar file must contain canonical instrument IDs, OHLCV, trade dates, and timezone-aware `source_asof` timestamps. `turnover` is optional. For benchmark index data, use `scripts/Import-Index-Bars.ps1` with `index_id` instead of `instrument_id`. Both importers estimate required disk growth, read bounded batches, and commit each file as one transaction. See the [daily-bar](DAILY_BAR_IMPORT.md) and [index-bar](INDEX_BAR_IMPORT.md) contracts. No provider is bundled; obtain data under the selected source's terms.

## Backup

Stop Agu first with Ctrl+C in the server window. Then run:

```powershell
.\scripts\Backup-Local.ps1
```

By default, backups are written to `AGU_DATA_DIR\backups`. The script checks that port 8000 is not listening, runs a DuckDB checkpoint, copies the database, and writes a SHA-256 sidecar file. An alternate backup directory can be supplied as a parameter.

## Restore

Stop Agu first. Then run:

```powershell
.\scripts\Restore-Local.ps1 -BackupPath "D:\AguData\backups\agu_YYYYMMDD_HHMMSS.duckdb"
```

The script verifies the SHA-256 sidecar when present, copies and verifies the restore file, preserves the current database as a pre-restore backup, and only then replaces it. It rolls the previous database back if the final replacement fails. Start Agu and run `Check-Local.ps1` after restoration.

## Resource and safety boundaries

- DuckDB memory limit defaults to 3 GB; DuckDB threads default to 2; API worker count defaults to 1.
- Data storage requires a 10 GB free-space reserve by default.
- Backtests cap each execution-data load at 1,000 instruments and 250 exchange sessions.
- The installer does not initialize the database, import market data, start a background service, or configure broker credentials.
- Backup and restore require the API process to be stopped to avoid copying an open DuckDB file.
- The scripts are syntax-checked by Windows CI. They have not yet been executed on the user's physical Windows 10 machine; final local deployment acceptance remains a separate step.
