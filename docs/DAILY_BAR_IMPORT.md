# Streaming Daily-Bar File Import

Agu can import a provider-exported CSV or Parquet file into the local `daily_bars` table without loading the entire file into Python memory or copying it to a temporary staging file.

## Required file schema

Required columns:

- `instrument_id`: canonical identifier such as `600000.SH`.
- `trade_date`: ISO date `YYYY-MM-DD`.
- `open`, `high`, `low`, `close`: positive prices.
- `volume`: non-negative integer.
- `source_asof`: timezone-aware (CSV timestamp text is preserved for strict validation) ISO-8601 timestamp, e.g. `2026-12-18T16:00:00+08:00`.

Optional column:

- `turnover`: non-negative decimal; missing values or a missing column are stored as null.

The importer rejects a missing or timezone-naive `source_asof`. This is deliberate: a bar without source-time provenance cannot safely participate in historical point-in-time research. The ingestion timestamp is recorded separately by the database and is not substituted for a missing source timestamp.

## PowerShell import

Stop Agu first so the writer can acquire DuckDB safely. Then run:

```powershell
.\scripts\Import-Daily-Bars.ps1 `
  -FilePath "E:\MarketData\daily_bars.parquet" `
  -Source "provider-name" `
  -BatchId "provider-daily-20261218-v1" `
  -BatchSize 5000
```

The batch ID must be unique. A failed batch is recorded; use a new batch ID for a corrected retry. Re-importing identical rows under a new batch ID does not duplicate the immutable source-version key.

## Resource and transaction behavior

- CSV is read as raw text before timestamp parsing, preventing DuckDB from silently assigning UTC to timezone-naive values; Parquet uses column projection.
- Only the required columns are selected and cast to strings before row conversion, preserving decimal precision.
- Rows are fetched in bounded batches; default batch size is 5,000, configurable from 1 to 50,000.
- The reader connection is capped at 512 MB and two threads.
- The CLI estimates additional growth as at least 1 GB, or 3x CSV / 5x Parquet input size, plus the configured free-space reserve. This is a conservative planning heuristic, not a guarantee of exact final database size.
- The existing writer uses the configured DuckDB memory limit, disk reserve, and atomic transaction.
- No full-file Python list, duplicate staging database, or temporary copy is created.
- If any row fails validation, the complete batch rolls back; no partial daily-bar batch is committed.

This is a local file adapter, not a licensed market-data provider. The user must choose and obtain source data under the provider's terms. The importer handles daily bars only; index bars and other datasets retain their own ingestion contracts.
