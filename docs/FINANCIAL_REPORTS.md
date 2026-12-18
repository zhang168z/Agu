# Financial report version history

Schema migration 9 adds `financial_report_versions`. It is an append-only provider-neutral
contract for income, balance-sheet, cash-flow, and financial-indicator reports.

Every record requires:
- instrument identifier and statement type;
- report period end and period basis (`quarter`, `ytd`, or `annual`);
- official announcement/publication timestamp;
- provider availability timestamp (`source_asof`);
- source identifier, currency, and a validated map of numeric metrics.

Both announcement_at and source_asof must be timezone-aware. An as-of query includes a
report only when both timestamps are no later than the requested cutoff. This prevents
a provider from exposing a report before its official publication time, even if the
provider API delivered the row early.

Versions are keyed by instrument, statement type, period, source, source timestamp,
and normalized payload hash. Re-importing an identical payload is idempotent. Distinct
payloads at the same latest source timestamp are treated as ambiguous; that report key
is excluded and counted instead of selecting an arbitrary version. Queries require an
explicit source and never blend providers silently.

Endpoint:

    GET /api/v1/market-data/fundamentals/reports/asof?source=provider-id&asof=...

Optional filters: instrument_id, statement_type, start_period, end_period, and limit.
The initial metric vocabulary is deliberately bounded and validated; provider-specific
field mapping must happen in an adapter before ingestion.

Limitations:
- Existing data is not backfilled into this table during migration. Only reports ingested
  after schema version 9 are available through this point-in-time history.
- This layer stores normalized source reports; it does not yet calculate TTM metrics,
  growth rates, valuation ratios, or accounting-quality scores.
- `period_basis` must be respected when deriving quarterly or trailing-twelve-month
  flows. YTD and annual cumulative values must not be summed as if they were discrete
  quarters.
- No external provider is enabled by this schema. Data-source terms, attribution,
  completeness, and amendment behavior must be reviewed before production imports.
- This is not yet a complete point-in-time research universe; instrument delistings,
  classification history, corporate actions, and source revisions must all be aligned.