# Daily Automation & Operations

Phase 7 adds automated daily research report generation, backup retention,
and a safe dry-run-by-default Windows Scheduled Task helper.

## Scripts

- `scripts/daily_ops.py`: CLI wrapper calling `agu.daily_ops.generate_daily_ops_report`.
- `scripts/Run-DailyOps.ps1`: runs optional `-SyncFqgate`, generates daily Markdown/JSON
  report into `<AGU_DATA_DIR>/reports/`, and runs optional `-Backup` with retention
  pruning (`-KeepBackups 14`).
- `scripts/Register-DailyTask.ps1`: prints the exact `schtasks /Create` command by
  default (`-DryRun`). Pass `-Apply` explicitly to register the weekday task.

## API Endpoints

- `POST /api/v1/research/daily-reports/generate`
- `GET /api/v1/research/daily-reports`
- `GET /api/v1/research/daily-reports/{filename}`
