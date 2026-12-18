# Consolidated daily review API

The on-demand endpoint is:

    GET /api/v1/market-data/daily-review?index_id=000001.SH&trade_date=YYYY-MM-DD&asof=YYYY-MM-DDTHH:MM:SS%2B08:00

It combines:
- Selected index trend and risk indicators.
- Advance/decline breadth.
- Observed market turnover and turnover coverage.
- Matched-session turnover expansion.
- Daily price-limit states and classification coverage.
- Session-based limit-up ladder and first-to-second-board promotion statistics.
- Experimental market-regime score and component availability.

The response includes warnings when required inputs are missing or when price-limit,
streak, or matched-turnover coverage is below 50%. Warnings are data-quality signals,
not market forecasts.

This endpoint calculates the review on demand. It does not yet persist a signed,
immutable daily report or per-component source lineage. That remains a separate
deliverable; until then, the response's asof value is the common requested information
cutoff, not proof that all providers published their values at that exact instant.
