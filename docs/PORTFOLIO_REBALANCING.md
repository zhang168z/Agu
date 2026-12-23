# Portfolio target-weight rebalancing

The technical-momentum strategy supports periodic equal-weight rebalancing of
the latest point-in-time candidate basket.

## Configuration

`rebalance_every_screens` controls the cadence in candidate-screen events
(default 4, allowed 1–20). A value of 4 means the strategy evaluates a new
equal-weight target basket after every four subsequent candidate screens.
The target basket contains up to `max_positions` candidates from that screen.
The total target invested value is `equity * (1 - cash_buffer_fraction)`,
divided equally among selected candidates.

## Execution and constraints

- Rebalancing is decided after the screen close and orders target only the next
  session open. It does not use same-close fills.
- Holdings outside the target basket are scheduled for liquidation; overweight
  holdings are trimmed and underweight or new holdings are topped up.
- Sells are generated before buys. Buy quantities are limited by current cash
  after retaining the configured cash reserve; unspent sell proceeds are not
  assumed before they actually settle through the ledger.
- A rebalance target remains pending until actual holdings reach the target.
  Unfilled orders are therefore retried on later sessions. T+1 sellability is
  recalculated each session; unsellable lots are not force-sold.
- The existing execution ledger continues to enforce opening-price slippage,
  fees, suspensions, volume, price limits, lot sizes, and T+1. Failed fills do
  not alter positions or cash.
- If any current holding lacks a usable mark, a new target basket is not
  calculated for that screen. The strategy keeps existing positions rather
  than sizing against incomplete equity.

This is equal-weight basket rebalancing, not arbitrary user-defined per-symbol
weights or tax-lot optimization. Daily OHLCV cannot model opening-auction queue
priority or partial fills, and this remains a research simulation rather than
broker-grade execution.
