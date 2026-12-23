# Backtest Signal and Exit Attribution

Backtest trades expose two independent reason fields:

- `reason` describes the execution engine outcome (for example, `open_price_with_configured_slippage`, `missing_daily_bar`, or `t_plus_one_restriction`).
- `signal_reason` describes why the strategy or caller submitted the order. It is optional for explicit orders that do not supply an attribution.

The technical-momentum strategy uses these values:

| Order intent | `signal_reason` |
| --- | --- |
| Initial technical-momentum entry | `technical_entry` |
| Candidate-based vacant-slot refill | `portfolio_entry` |
| Fixed stop-loss | `stop_loss` |
| Trailing stop | `trailing_stop` |
| Maximum holding period | `max_holding_period` |
| Close-confirmed moving-average exit | `moving_average_trend` |
| Periodic target-portfolio adjustment | `portfolio_rebalance` |

When multiple risk exits trigger on the same close, attribution priority is fixed stop-loss, trailing stop, maximum holding period, then moving-average trend. The selected risk reason remains attached while an exit is pending and is preserved across unfilled or T+1-blocked retries. A risk exit takes precedence over a portfolio rebalance for the same holding.

The API returns both fields in each trade. They must not be conflated: a strategy can request a stop-loss exit while the execution engine reports that the sell was rejected by T+1 or left unfilled because the security was suspended.
