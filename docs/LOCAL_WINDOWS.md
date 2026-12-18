# Windows 10 local deployment

This is a local-first deployment profile. The launcher binds only to loopback and
never initializes the database automatically.

## Prerequisites

- Windows 10 x64.
- Python 3.13 and Node.js 22 or newer.
- Git and a working copy of this repository.
- Place the repository, Python virtual environment, and persistent data on a suitable
  non-system volume when possible. Confirm physical disk numbers before treating drive
  letters as separate storage or backups.

## One-time setup

From the repository root in PowerShell:

    py -3.13 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
    Copy-Item .env.example .env

Edit .env and set AGU_DATA_DIR to an absolute directory on the chosen data volume.
Do not leave persistent data on the system drive when it has limited free space.
The default profile caps DuckDB at 3 GB and two threads; raise these only after
measuring real peak memory and disk use.

Build the dashboard:

    .\scripts\Build-Frontend.ps1

Start the application:

    .\scripts\Start-Local.ps1

The dashboard is served at http://127.0.0.1:8000/; the API is under /api/v1/.
The launcher checks the configured data volume and requires at least
AGU_MIN_FREE_DISK_GB free before starting. It refuses a C: data path unless
AGU_ALLOW_SYSTEM_DRIVE=true is explicitly set.

## Storage initialization gate

In a second PowerShell window:

    .\scripts\Check-Local.ps1

Review the reported data path, free space, and can_initialize value. Only after
confirming the physical disk and storage plan should the database be initialized
through the explicit POST /api/v1/system/storage/initialize endpoint. Startup
does not create the data directory or database.

The free-space threshold is a startup guard, not an estimate for a full-market
historical import. Before large imports, estimate the raw, normalized, versioned,
Parquet, temporary, and backup footprints separately.
