# Market Sentiment & Multi-Period Sector Rotation

Phase 3.2 adds point-in-time multi-index overview, large-cap vs. growth style
divergence, multi-session market sentiment trend series, and enriched sector
rotation ranking.

## Endpoints

- `GET /api/v1/market-data/indices/overview`
  - Query params: `trade_date`, `asof` (timezone-aware), optional `index_ids`
    (comma-separated, defaults to `000001.SH,000300.SH,399001.SZ,399006.SZ`).
  - Returns per-index regime snapshots, trend counts (`bullish_count`,
    `mixed_count`, `bearish_count`, `unavailable_count`), and `style_divergence`
    (`399006.SZ` minus `000300.SH` 5d/20d return spread).
- `GET /api/v1/market-data/sentiment/trend`
  - Query params: `trade_date`, `asof` (timezone-aware), `lookback_sessions`
    (`5`–`60`, default `20`).
  - Returns daily breadth (`advancers`, `decliners`, `unchanged`,
    `advance_ratio_pct`, `median_return_pct`), `total_turnover`, and
    `up_5pct_count` / `down_5pct_count` / `net_strong_count`.
- `GET /api/v1/market-data/sectors/rotation`
  - Query params: `trade_date`, `asof` (timezone-aware), `limit` (`1`–`200`),
    optional `sector_type`, `sort_by` (`return_5d_pct`, `return_1d_pct`,
    `return_10d_pct`, `return_20d_pct`, `rs_5d_pct`, `rank_change`),
    optional `benchmark_index_id` (default `000300.SH`).
  - Preserves all existing response fields while adding `return_1d_pct`,
    `return_10d_pct`, `rs_5d_pct`, `rs_20d_pct`, `turnover_ratio_5d`,
    `rank_5d`, `rank_20d`, `rank_change`, and `rotation_stage`.

## Rotation Stages

- `leading`: 5d ≥ 0 and 20d ≥ 0
- `improving`: 5d ≥ 0 and 20d < 0
- `weakening`: 5d < 0 and 20d ≥ 0
- `lagging`: 5d < 0 and 20d < 0
- `insufficient_history`: missing 5d or 20d return
