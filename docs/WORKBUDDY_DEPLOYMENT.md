# WorkBuddy Deployment Runbook

Use this runbook only after the required Draft PR stack has been reviewed and merged, or when the user explicitly selects an approved commit. Do not deploy an unreviewed Draft branch as if it were a release.

## One-pass execution objective

WorkBuddy should perform one consolidated deployment pass and return a single evidence-based report. Do not repeat completed inventory steps or make successive speculative environment changes.

1. Inspect the actual Windows version, architecture, Python launcher, Node/npm versions, code-volume free space, and all available fixed data volumes.
2. Select a non-system data volume with at least 10 GB free. Prefer the volume with the largest free space; do not assume a drive letter. Keep the code checkout on a volume with at least 5 GB free.
3. Confirm Python 3.13 x64 and Node.js 22+ are available. Install only missing prerequisites; do not replace a working compatible installation.
4. Download the approved repository commit/archive. The original deleted project databases and market-data assets do not exist and must not be searched for or reused.
5. Run the installer once with the selected absolute data path, for example:
   `powershell -ExecutionPolicy Bypass -File .\scripts\Install-Local.ps1 -DataDirectory "E:\AguData"`
6. Start the service with `scripts\Start-Local.ps1`, then run `scripts\Check-Local.ps1` in another PowerShell window.
7. Verify the health endpoint, dashboard, resolved DuckDB path, schema/storage plan, free-space reserve, and loopback-only binding.
8. Stop before database initialization. Present the exact database path and storage plan to the user. Initialize only after explicit user approval by running `scripts\Initialize-Storage.ps1` and typing `INITIALIZE`.
9. Do not import market data until the provider/source, licensing, coverage, update cadence, and storage budget are approved. After approval, stop the API and import normalized files using the guides: [core reference data](REFERENCE_DATA_IMPORT.md), [sector and price-limit data](SECTOR_AND_PRICE_LIMIT_IMPORT.md), [security daily bars](DAILY_BAR_IMPORT.md), [index bars](INDEX_BAR_IMPORT.md), and [financial statements](FINANCIAL_REPORT_IMPORT.md). Use unique batch IDs, consistent source identifiers, and actual timezone-aware source timestamps. Each CLI estimates disk growth and uses bounded reader memory. Adjustment-factor and sector history limitations are documented in their guides; do not treat those datasets as fully revision-reproducible yet.

## Required evidence in the final report

- Approved commit SHA and repository version.
- Windows edition/build and architecture.
- Python and Node versions.
- Code directory and persistent data directory.
- Free bytes before and after installation on both volumes.
- Python package installation and frontend build result.
- `/healthz` and storage-plan output.
- Whether the database is still uninitialized or explicitly initialized.
- Confirmation that the API listens only on `127.0.0.1:8000`.
- Any failed check, exact error, and the one consolidated correction made.

Do not claim physical-machine acceptance from GitHub CI alone. Do not expose the local unauthenticated API to a LAN or public network. Keep backup/restore operations separate and stop the API before running them.
