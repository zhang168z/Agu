# Backtest Exit Attribution

The backtest result includes an `exit_attribution` collection grouped by the order's `signal_reason`. It is calculated from sell orders in the same metric window as the headline backtest metrics. For walk-forward evaluation, each fold therefore reports attribution for that fold's out-of-sample window only.

Each group reports:

- `sell_order_count`: all submitted sell orders in the group, including retries.
- `filled_exit_count`, `unfilled_exit_count`, and `rejected_exit_count`: execution outcomes.
- `total_realized_pnl`: sum of realized P&L from filled sell orders. The ledger uses FIFO lots and subtracts the sell-side execution fees; acquisition costs already include buy-side fees.
- `total_exit_fees`: sell-side fees charged on filled exits.
- `profitable_exit_count` and `losing_exit_count`: filled exits with realized P&L above or below zero. Break-even exits are included in the win-rate denominator but neither count.
- `win_rate_pct`: profitable filled exits divided by all filled exits with realized P&L. It is null when no exit in the group filled.
- `average_realized_pnl`: average realized P&L per filled exit; null when no exit filled.

A null `signal_reason` group represents caller-submitted sell orders without attribution. Retries are counted as separate sell orders, so the execution-outcome counts describe order attempts, not unique position-level exit events. This report is descriptive accounting, not a causal estimate of strategy alpha. Dividends, corporate actions, financing costs, and taxes outside the configured execution-cost model are not included.
