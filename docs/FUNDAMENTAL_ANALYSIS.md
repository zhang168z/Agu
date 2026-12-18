# Point-in-time fundamental snapshot v1

Endpoint:

    GET /api/v1/market-data/fundamentals/analysis/asof?source=provider-id&instrument_id=600000.SH&asof=...

The endpoint first retrieves only financial report versions from the explicitly selected
provider that satisfy both announcement_at <= asof and source_asof <= asof. It then
derives a conservative snapshot:
- TTM revenue and parent net profit;
- year-over-year growth when a comparable prior TTM window is available;
- TTM operating cash flow and operating-cash-flow / parent-net-profit ratio;
- latest total assets, liabilities, and parent equity;
- debt-to-asset ratio, ROE, gross margin, and net margin when available.

TTM derivation rules:
- `annual`: use the annual value for a December year-end report;
- `ytd`: previous fiscal-year annual + current YTD - prior-year comparable YTD;
- `quarter`: sum four consecutive discrete quarters.

If a required period or metric is missing, the corresponding TTM value remains null;
the engine does not fill gaps with zero or silently mix cumulative YTD with discrete
quarter values. `data_quality` is `missing`, `partial`, `stale`, or `ready`; warnings
describe incomplete comparisons and missing statement fields.

All input reports are rechecked against the requested cutoff and source in the analysis
layer, in addition to the database query. Future period ends, future announcements,
future provider availability, and reports from other sources are excluded.

Limitations:
- This endpoint requires normalized reports to have been ingested. No external
  financial-data provider is enabled by default.
- No valuation multiples, cash-flow forecasts, accounting-fraud detection, or sector
  normalization are included in v1.
- Fiscal calendars that do not follow calendar quarters, special report amendments,
  and unusual statement formats require provider mapping and explicit handling.
- TTM metrics are research features, not buy/sell recommendations. Backtest use still
  requires a historical point-in-time universe and complete source-version coverage.