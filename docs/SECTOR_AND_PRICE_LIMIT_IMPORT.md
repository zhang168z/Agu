# Sector and price-limit file import

Agu supports bounded CSV/Parquet imports for sector reference data and immutable
price-limit rule versions. Stop the API and initialize the database before
running any import.

## Supported datasets

| Dataset | Required columns | Optional columns |
|---|---|---|
| `sector_master` | `sector_id,sector_name,sector_type,source_asof` | none |
| `sector_membership` | `sector_id,instrument_id,effective_from,source_asof` | `effective_to` |
| `sector_daily_bars` | `sector_id,trade_date,open,high,low,close,volume,source_asof` | `turnover` |
| `price_limit_rules` | `exchange,board,security_status,effective_from,no_limit_first_sessions,tick_size,source_asof` | `effective_to,limit_pct` |

Dates use ISO `YYYY-MM-DD`; all source_asof values must include explicit
timezone offsets. CSV is read as raw text before parsing, so naive timestamps
cannot be silently assigned UTC. For price-limit rules, `limit_pct` may be
blank for no-limit rules; the import `-Source` value is recorded as the rule's
source. A price-limit rule requires a positive tick size and a valid effective
date interval. Conflicting payloads for the same exchange/board/status/effective
date/source/source_asof key fail the entire batch instead of silently keeping
one version.

## Windows import

Example commands:

```powershell
.\scripts\Import-Market-Reference.ps1 -Dataset sector_master -FilePath "E:\MarketData\sectors.csv" -Source "provider-a" -BatchId "sectors-provider-a-202612"
.\scripts\Import-Market-Reference.ps1 -Dataset sector_membership -FilePath "E:\MarketData\sector_membership.csv" -Source "provider-a" -BatchId "sector-membership-provider-a-202612"
.\scripts\Import-Market-Reference.ps1 -Dataset sector_daily_bars -FilePath "E:\MarketData\sector_bars.parquet" -Source "provider-a" -BatchId "sector-bars-provider-a-202612"
.\scripts\Import-Market-Reference.ps1 -Dataset price_limit_rules -FilePath "E:\MarketData\price_limit_rules.csv" -Source "exchange-rules-provider" -BatchId "price-rules-provider-202612"
```

The readers use a 512 MB memory limit, two threads, bounded batches, and a
temporary directory below the configured data volume. The CLI checks free disk
space before opening the writer. A failed batch is rolled back and recorded;
use a new batch ID for retries.

## History and provenance limitations

Price-limit rules are append-only and selected by effective date plus
source-availability timestamp and ingestion timestamp; a rule imported after
the requested historical cutoff is excluded even if its provider timestamp is
earlier. Sector master, sector membership, and sector
daily bars currently use latest-state upserts rather than immutable revision
tables. Their source timestamps support freshness and query cutoffs, but an
older correction already overwritten cannot be reconstructed for a prior
point-in-time query. Do not treat sector history as fully revision-reproducible
until immutable sector version tables are delivered.
