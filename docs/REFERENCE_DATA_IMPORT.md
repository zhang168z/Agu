# Reference-data file import

Agu provides a bounded CSV/Parquet importer for four reference datasets. No
instrument master, trading calendar, or adjustment data is bundled with the
application.

## Supported datasets

| Dataset | Required columns | Optional columns |
|---|---|---|
| `instrument_master` | `instrument_id,symbol,exchange,name,instrument_type,status` | `list_date,delist_date,source_asof` |
| `trade_calendar` | `exchange,trade_date,is_open` | `previous_trade_date,source_asof` |
| `adjustment_factors` | `instrument_id,trade_date,adj_factor` | `source_asof` |
| `instrument_classifications` | `instrument_id,exchange,board,security_status,effective_from,source_asof` | `listing_date,effective_to` |

Dates use ISO `YYYY-MM-DD`. Boolean calendar values accept true/false or 1/0.
Every supplied source_asof timestamp must include an explicit timezone offset.
For point-in-time research, include source_asof in all files; rows without a
source timestamp cannot be used as historical source-version evidence.
Instrument classifications require `source_asof`.

Adjustment-factor imports write both the latest-state `adjustment_factors` table
and the append-only `adjustment_factor_versions` history when `source_asof` is
present. Schema v15 point-in-time reads are provider-scoped and require both
provider publication time and local ingestion time to be no later than the
requested cutoff. Rows without `source_asof` remain available only as
latest-state data and are not historical source-version evidence. Existing
databases migrated to v15 can backfill only surviving current rows with a
source timestamp; overwritten revisions cannot be reconstructed.

CSV columns are initially read as text so naive timestamps cannot be silently
interpreted as UTC. The reader uses a 512 MB memory limit, two threads, and
bounded batches. Each dataset import is transactional and uses a unique batch ID.

## Windows import

Stop the Agu API before importing. The database must already be initialized.
Use one command per dataset, with source IDs that match the actual provider:

```powershell
.\scripts\Import-Reference-Data.ps1 -Dataset instrument_master -FilePath "E:\MarketData\instruments.csv" -Source "provider-a" -BatchId "instrument-master-provider-a-202612"
.\scripts\Import-Reference-Data.ps1 -Dataset trade_calendar -FilePath "E:\MarketData\calendar.csv" -Source "provider-a" -BatchId "calendar-provider-a-202612"
.\scripts\Import-Reference-Data.ps1 -Dataset adjustment_factors -FilePath "E:\MarketData\adjustments.parquet" -Source "provider-a" -BatchId "adjustments-provider-a-202612"
.\scripts\Import-Reference-Data.ps1 -Dataset instrument_classifications -FilePath "E:\MarketData\classifications.csv" -Source "provider-a" -BatchId "classifications-provider-a-202612"
```

The CLI estimates disk growth and preserves the configured free-space reserve
before opening the writer. Temporary files are placed below the configured
data directory. A failed batch rolls back its writes and records a failed batch
status; use a new batch ID for a retry.

This importer does not yet load price-limit rules, sector masters/membership,
or sector bars. Those datasets remain separate prerequisites for full market
breadth, sector rotation, and execution-aware historical backtests. Review
provider licensing, attribution, rate limits, caching, and redistribution
permissions before acquiring or importing data.
