# Streaming Index-Bar File Import

Index history can be imported separately from security daily bars so benchmark comparisons can use immutable source revisions.

## Required file schema

Required columns:

- `index_id`: canonical index identifier, e.g. `000300.SH`.
- `trade_date`: ISO date `YYYY-MM-DD`.
- `open`, `high`, `low`, `close`: positive prices.
- `volume`: non-negative integer.
- `source_asof`: timezone-aware (CSV timestamp text is preserved for strict validation) ISO-8601 timestamp, e.g. `2026-12-18T16:00:00+08:00`.

Optional column: `turnover`.

The importer stores each source revision in `index_daily_bar_versions`. Benchmark queries select the latest eligible revision by source timestamp and ingestion timestamp; conflicting payloads at the same source timestamp are excluded. A missing or timezone-naive source timestamp is rejected and is never substituted with the local ingestion time.

## PowerShell import

Stop Agu first, then run:

```powershell
.\scripts\Import-Index-Bars.ps1 `
  -FilePath "E:\MarketData\csi300.parquet" `
  -Source "index-provider" `
  -BatchId "csi300-daily-20261218-v1" `
  -BatchSize 2000
```

The script estimates disk growth before opening the writer, uses a 512 MB reader with two threads, streams bounded batches, and commits the complete file transactionally. Batch IDs must be unique. The index importer is separate from the security daily-bar importer; neither selects or licenses a provider.
