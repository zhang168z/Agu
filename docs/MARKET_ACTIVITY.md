# Point-in-time market turnover expansion

`GET /api/v1/market-data/activity/turnover-expansion` compares the requested
session with each instrument's exchange-specific previous open session.

The endpoint:
- Excludes bars with a null source timestamp or a source timestamp after the requested
  as-of cutoff.
- Requires an instrument-master exchange mapping and an open-session calendar row with
  a known previous trade date.
- Compares turnover only when both current and previous bars exist and both turnover
  values are non-null.
- Reports current observed instruments, matched previous bars, matched turnover
  instruments, and matched turnover coverage against the current observed count.
- Computes expansion from the matched cohort only:
  (current matched turnover / previous matched turnover - 1) × 100.

The result is not a claim about the full A-share market unless the provider's instrument
universe, exchange calendar, and turnover completeness have independently been verified.
A zero or missing previous turnover yields a null expansion rather than division by zero.
