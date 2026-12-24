# Fundamental quality diagnostics

Agu exposes conservative, point-in-time fundamental diagnostics at
`GET /api/v1/market-data/fundamentals/analysis/asof`. The response includes
`quality_profile` and stable machine-readable `quality_flags` in addition to
the underlying financial ratios and data-quality fields.

## Rule flags

| Flag | Rule |
|---|---|
| `non_positive_ttm_parent_profit` | TTM parent net profit is zero or negative. |
| `non_positive_parent_equity` | Latest available parent equity is zero or negative. |
| `high_debt_to_asset_ratio` | Total liabilities / total assets exceeds 70%. |
| `negative_operating_cash_flow_with_positive_profit` | TTM parent net profit is positive while TTM operating cash flow is negative. |
| `weak_operating_cash_flow_conversion` | TTM parent net profit is positive and operating cash flow / parent net profit is below 0.5, but not negative. |
| `material_revenue_contraction` | Comparable TTM revenue growth is below -10%. |
| `material_profit_contraction` | Comparable TTM parent net profit growth is below -10%. |
| `stale_financial_reports` | The latest income period is more than 180 calendar days before the query cutoff. |

## Profile semantics

- `insufficient_data`: no usable income statement period.
- `stale_data`: the latest income period is older than 180 days.
- `limited_data`: the underlying fundamental snapshot is partial.
- `no_rule_flags`: the snapshot is ready and none of the listed rules fired.
- `watch`: one rule fired.
- `multiple_flags`: two or more rules fired.

These are screening diagnostics, not credit ratings, investment recommendations,
or sector-neutral scores. In particular, debt, margins, cash conversion, and
growth norms vary by industry and business model. A missing value does not mean
a risk is absent; partial/stale coverage is surfaced separately. The rules do
not include valuation multiples because reliable point-in-time market
capitalization, share-count, and corporate-action-adjusted denominator history
has not yet been validated.

All report inputs remain subject to source selection, announcement-time,
provider-availability, ingestion-time, and same-timestamp ambiguity cutoffs.
