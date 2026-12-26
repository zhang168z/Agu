# Adjustment-factor history and point-in-time reads

Agu stores adjustment-factor revisions in the append-only
`adjustment_factor_versions` table. Each revision carries the instrument,
trade date, decimal factor, provider identifier, provider publication timestamp
(`source_asof`), local ingestion timestamp (`ingested_at`), and deterministic
payload hash.

## Point-in-time read contract

`agu.adjustments.load_adjustment_factor_history` requires an explicit
provider identifier and an offset-aware cutoff. A revision is visible only
when both `source_asof <= asof` and `ingested_at <= asof`. The provider filter
is mandatory: factors from different vendors must not be mixed because their
factor direction, normalization, and basis-date conventions may differ.

For each instrument and trade date, the reader selects the latest visible
provider revision by publication time and then ingestion time. If the latest
revision has multiple payload hashes at identical timestamps, the reader raises
`LookupError`; it does not guess which payload is authoritative.

The query is bounded to 1,000 instrument identifiers and an explicit date
range. It returns only factor history; it does not load price bars or mutate
the database.

## HTTP API

The read-only endpoint is:

`GET /api/v1/market-data/adjustment-factors/asof`

Required query parameters:

- `source`: exact provider/source identifier used at import time.
- `asof`: ISO-8601 timestamp with an explicit UTC offset.
- `instrument_ids`: one or more repeated query parameters, up to 1,000.
- `start_date` and `end_date`: inclusive ISO calendar dates.

Example:

```text
/api/v1/market-data/adjustment-factors/asof?source=provider-a&asof=2026-12-25T09%3A00%3A00%2B08%3A00&instrument_ids=600000.SH&instrument_ids=000001.SZ&start_date=2026-12-01&end_date=2026-12-25
```

A missing v15 history table returns HTTP 409; invalid bounds or a timezone-naive
cutoff return HTTP 422; ambiguous latest revisions return HTTP 409. The API
opens the database read-only and does not perform adjustment arithmetic.

## Deliberate limitations

This read contract does not yet calculate unadjusted, forward-adjusted, or
backward-adjusted OHLCV. A calculation must first declare the provider's factor
convention and its normalization/basis date, then prove the chosen ratio against
known corporate-action examples. Treating a vendor's raw factor as a universal
multiplier would risk reversing adjustment direction or applying the wrong
anchor.

Corporate-action cash flows, share-count changes, position-lot transformations,
and dividend-aware realized returns remain separate backtest work. No
corporate-action-aware backtest capability is claimed by this reader.
