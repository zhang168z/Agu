# Immutable daily-review snapshots

Schema migration 10 adds `market_review_versions`, an append-only store for consolidated
daily market-review reports.

Endpoints:

    POST /api/v1/market-data/daily-review/snapshots
    GET  /api/v1/market-data/daily-review/snapshots?start_date=...&end_date=...&index_id=...

The POST body is a validated `MarketDailyReviewResponse` previously obtained from the
on-demand daily-review endpoint. The server stores the exact submitted report, computes
a canonical SHA-256 payload hash, and extracts the `asof` timestamp of each component
(index, breadth, activity, turnover expansion, price limits, limit ladder, and regime).

An identical retry is idempotent. If a report for the same market date, index, and
cutoff changes because a source snapshot or calculation changes, the new payload is
stored as a separate version rather than overwriting the previous one. GET returns
the stored report and component timestamps for audit and replay.

Important scope note: POST persists the validated report supplied by the caller; it
does not independently rerun or verify the market calculations. The snapshot preserves
the report's evidence and timestamps as submitted. A future scheduled server-side
workflow should calculate and persist the report in one controlled operation.

Snapshots are local database artifacts. They do not send market reports or account
information to external model providers. Retention and backup policies must preserve
the versions needed to reproduce historical research.