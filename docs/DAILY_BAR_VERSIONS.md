# Daily-bar source version history

Schema migration 8 adds `daily_bar_versions`, an append-only history of daily-bar
payloads whose provider source-availability timestamp (`source_asof`) is known.

Each version is keyed by instrument, trade date, source, source timestamp, and a
SHA-256 hash of the normalized payload. Re-importing the same payload at the same
source timestamp is idempotent. Different payloads published with the same timestamp
are both retained rather than silently overwritten; consumers must treat that
same-source/same-timestamp conflict as ambiguous.

`daily_bars` remains the compact latest-canonical table used by existing overview
queries. Ingestion now chooses the newest timestamp within each bounded batch and
does not let an older or equal-timestamp conflicting row overwrite the canonical row.
All version inserts and canonical upserts commit or roll back in the same batch
transaction.

Rows with a null source_asof are still accepted into `daily_bars` for operational
compatibility, but are not inserted into `daily_bar_versions`. They cannot be used
as point-in-time evidence.

Schema migration does not backfill existing `daily_bars` rows into the version table:
those rows do not contain recoverable earlier source revisions. Only timestamped rows
ingested after migration are available through the as-of endpoint. Existing canonical
history must not be relabelled as immutable point-in-time evidence.

This is the first revision-history layer, not yet a complete point-in-time data
service. Research and backtest queries must select an explicit provider/source and
information cutoff, exclude ambiguous same-timestamp payload conflicts, and account
for instrument-universe and corporate-action history. Index, sector, financial, and
classification datasets still need equivalent immutable source-version handling.

The version table increases storage use. It stores only changed, timestamped source
payloads (deduplicated by content hash), not duplicate copies of unchanged rows.
Measure actual growth during provider onboarding before choosing retention or archive
policies; do not delete versions needed by research lineage.

## Source-specific point-in-time read API

The read-only endpoint is:

    GET /api/v1/market-data/daily-bars/asof?source=provider-id&asof=YYYY-MM-DDTHH:MM:SS%2B08:00

Optional filters are start_date, end_date, instrument_id, and limit (1–2,000).
A source identifier is mandatory: values from different providers are never silently
merged into one historical series.

For each instrument/session/source, the query selects the latest source_asof no later
than the requested cutoff. If that latest timestamp has multiple distinct payload
hashes, the key is excluded and counted in ambiguous_keys. It does not fall back to
an older version and pretend the conflict did not happen. The caller must resolve the
source conflict or accept an explicit data gap.

This API is the first consumer of daily_bar_versions. Existing market overview and
technical screening endpoints still read daily_bars, the latest canonical table, and
must not be used as revision-aware historical backtest evidence.
