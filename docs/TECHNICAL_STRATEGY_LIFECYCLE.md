# Technical strategy portfolio lifecycle

The technical-momentum backtest uses point-in-time screens on the configured
session frequency. Each screen is evaluated with the 09:00 Asia/Shanghai
information cutoff for the next open.

## Entry lifecycle

- The first screen creates the initial static entry orders.
- Subsequent screens populate a candidate queue keyed by their signal date.
- At each close, the strategy evaluates exits and considers only candidates
  screened on that same event date.
- Replacement buys target the next open; the strategy does not assume a
  same-close fill.
- A candidate already held, or already selected for the next session, is not
  bought again.
- The queue is capped at 1,000 distinct instruments across the run. The screen
  itself remains capped at 200 candidates and 250 sessions.

## Replacement sizing

For replacement entries, the callback estimates marked portfolio equity from
cash plus marked positions. It limits each new order to the smaller of the
configured per-position allocation and available cash after the cash reserve.
Quantities are rounded down to whole lots. Actual next-open execution still
checks cash, fees, slippage, suspensions, price limits, and T+1 through the
portfolio ledger; a gap can therefore reject an order.

The first screen's static orders use the initial-cash allocation schedule.
Replacement sizing is dynamic, but this iteration does not perform periodic
target-weight rebalancing or sell winners merely to restore target weights.

## Research limitations

This is a daily-OHLC research simulation, not a broker execution simulator.
The candidate queue is precomputed from point-in-time screens and bounded
before market-data loading; it is not a full-market intraday rescanner.
Walk-forward window planning exists separately, but the strategy is not yet
wired to fit parameters on training windows and report stitched out-of-sample
performance.
