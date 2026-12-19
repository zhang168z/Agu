# Walk-forward out-of-sample evaluation

The technical-momentum walk-forward endpoint executes chronological folds rather
than returning only a time-window plan:

`POST /api/v1/backtests/technical-momentum/walk-forward`

It accepts the technical-momentum backtest settings plus:

- `train_sessions`: number of warmup sessions in each rolling training window
  (or the minimum initial window in expanding mode).
- `test_sessions`: number of out-of-sample sessions per fold.
- `step_sessions`: distance between test-window starts; defaults to
  `test_sessions` and cannot be smaller, so test windows never overlap.
- `expanding`: retain all earlier sessions in later training windows when true;
  retain a fixed-length rolling training window when false.

## Evaluation semantics

This first implementation evaluates **fixed strategy parameters**. It does not
fit or optimize parameters from the training window. Training sessions are used
only to warm up the point-in-time technical indicators. No entry screens or
orders are generated before each fold's test start, and every fold begins with
fresh initial cash.

Each fold reports metrics from its test start onward. The close immediately
before the test window is the equity baseline; warmup-period observations and
trades are excluded from OOS trade counts, fees, returns, and drawdown. Entries
still use the 09:00 Asia/Shanghai point-in-time cutoff and execute no earlier
than the next session open.

The stitched OOS equity index starts at 100 and compounds each fold's test
returns in chronological order. Because test windows are disjoint, no OOS day
is counted twice. If a fold has an unavailable baseline or any unavailable OOS
equity observation, the stitched return and drawdown are withheld rather than
interpolated.

## Resource and interpretation limits

The full requested calendar is capped at 250 sessions, and each fold continues
to use the existing 1,000-instrument execution-data cap. The result is a
daily-OHLC research simulation with the existing T+1, price-limit, suspension,
slippage, and fee assumptions; it is not broker-grade execution or a guarantee
of unbiased historical performance. Historical provider coverage,
corporate actions, and survivorship-free universe validation remain separate
data-quality requirements.
