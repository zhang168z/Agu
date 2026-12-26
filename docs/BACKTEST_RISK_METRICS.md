# Annualized Backtest Risk Metrics

The backtest metrics include annualized return, annualized volatility, Sharpe ratio, and Calmar ratio when the equity series is suitable for daily risk measurement.

- Annualized return compounds the first-to-last measured equity ratio over 252 trading sessions per year.
- Annualized volatility is the sample standard deviation of daily close-to-close equity returns multiplied by the square root of 252.
- Sharpe ratio is the mean daily return divided by sample daily volatility, multiplied by the square root of 252. The assumed risk-free rate is zero.
- Calmar ratio is annualized return divided by maximum drawdown. It is null when maximum drawdown is zero or unavailable.

These metrics are withheld when the measured equity curve contains a missing/non-positive NAV, a stale position mark, or an unpriced position. This avoids presenting artificially smooth volatility or Sharpe values when prices are carried forward or missing. At least two daily return observations are required for volatility and Sharpe; annualized return can still be reported with one interval.

When an out-of-sample start date is configured, the calculation uses the equity close immediately before that date as its baseline and includes only subsequent OOS observations. The same calculation is applied independently to each walk-forward fold. The figures are descriptive backtest statistics, not a forecast or a guarantee of future performance.
