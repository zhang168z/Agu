# Benchmark-Relative Backtest Metrics

The explicit-order, technical-momentum, and walk-forward backtest APIs return a `benchmark_comparison`. The default index is `000300.SH` (CSI 300); callers may select another index through `benchmark_index_id`.

The comparison uses the same measured strategy sessions and reports:

- Benchmark cumulative and annualized return.
- Strategy cumulative return minus benchmark cumulative return (`excess_return_pct`).
- Beta, calculated as sample covariance of strategy and benchmark daily returns divided by sample benchmark-return variance.
- Annualized tracking error, calculated as the sample standard deviation of daily active returns multiplied by `sqrt(252)`.
- Information ratio, calculated as mean daily active return divided by daily active-return standard deviation, multiplied by `sqrt(252)`.

For ordinary backtests, the strategy baseline is initial cash and the benchmark baseline is the latest eligible index close before the first backtest session. For walk-forward folds, the baseline is the equity and index close immediately before that fold's OOS start. Training-period returns are excluded. Benchmark and strategy returns must cover identical sessions.

The comparison is marked unavailable, with a reason, when a benchmark close is missing, strategy NAV is stale/unpriced, or there are too few measured sessions. Beta is null when benchmark variance is zero; information ratio is null when active-return variance is zero. No missing index observations are interpolated.

**Data-provenance limitation:** `index_daily_bars` currently stores one upserted row per index/session rather than immutable source revisions. The loader checks the surviving row's `source_asof` and `ingested_at` against `data_asof`, but if a later import overwrote an older row, the prior revision cannot be reconstructed. A versioned index-bar history is still required for fully reproducible historical point-in-time benchmark comparisons. Corporate actions and total-return index adjustments depend on the selected provider's index series and are not synthesized by this calculation.
