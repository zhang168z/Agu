# Financial report file import

Agu accepts normalized CSV or Parquet financial-report files through a bounded,
transactional importer. No financial data is bundled with the application.

## File schema

One row represents one instrument, statement type, reporting period, and source
revision. Required columns:

| Column | Meaning |
|---|---|
| `instrument_id` | Canonical security identifier, e.g. `600000.SH`. |
| `statement_type` | `income`, `balance`, `cashflow`, or `indicator`. |
| `period_end` | Reporting-period end date, ISO `YYYY-MM-DD`. |
| `period_basis` | `quarter`, `ytd`, or `annual`. |
| `announcement_at` | Public announcement timestamp with an explicit timezone offset. |
| `source_asof` | Provider-availability/source snapshot timestamp with an explicit timezone offset. |
| `metrics_json` | JSON object whose keys are supported metric names and values are numeric strings or null. |

Optional `currency` defaults to `CNY`. Supported metric keys are:
`revenue`, `operating_revenue`, `operating_profit`, `net_profit`,
`parent_net_profit`, `basic_eps`, `total_assets`, `total_liabilities`,
`parent_equity`, `operating_cash_flow`, `cash_and_equivalents`,
`accounts_receivable`, `inventory`, `contract_liabilities`, `roe_pct`,
`roa_pct`, `gross_margin_pct`, `net_margin_pct`, and
`debt_to_asset_pct`.

Example CSV row (the JSON field must be CSV-quoted correctly):

```csv
instrument_id,statement_type,period_end,period_basis,announcement_at,source_asof,currency,metrics_json
600000.SH,income,2025-12-31,annual,2026-04-20T15:00:00+08:00,2026-04-20T16:00:00+08:00,CNY,"{""revenue"":""1000"",""parent_net_profit"":""100""}"
```

Do not convert a date-only or timezone-naive value into a made-up timestamp.
CSV columns are initially read as text so DuckDB cannot silently attach a timezone
to naive values. The provider's actual announcement time and data-availability
time must be preserved. Revisions should be separate rows with their actual source timestamp;
Agu retains them as immutable versions.

## Windows import

1. Stop Agu and confirm the database has been initialized.
2. Ensure the input file is on an accessible local disk and the data volume has
   the configured free-space reserve plus the estimated import growth.
3. Run from the repository PowerShell session:

```powershell
.\scripts\Import-Financial-Reports.ps1 `
  -FilePath "E:\MarketData\financial_reports.csv" `
  -Source "provider-a" `
  -BatchId "financial-reports-2026q4-provider-a"
```

Use a unique batch ID for every attempt. A failed batch rolls back its report
versions and records a failed batch status; use a new ID for a retry. The reader
uses a 512 MB DuckDB memory limit, two threads, and bounded fetch batches. Its
temporary directory is under the configured data volume.

The source value must match the source used when querying the fundamental
analysis endpoint. Review provider terms, attribution, rate limits, caching,
and redistribution permissions before acquiring or importing any data.
