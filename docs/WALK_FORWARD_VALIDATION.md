# Walk-forward validation windows

The `agu.walk_forward` module builds chronological training/test windows from
an already validated exchange-session calendar.

- Expanding mode is the default: each fold training window includes all
  sessions before that fold test window.
- Rolling mode keeps a fixed-size training window.
- Test windows are disjoint. The step may skip sessions, but may not be shorter
  than the test window.
- Every fold enforces `train_end < test_start`; input sessions must be unique
  and strictly increasing.
- A final incomplete test window is discarded. At least one complete fold is
  required.

Example:

```python
folds = build_walk_forward_folds(
    sessions, train_sessions=120, test_sessions=20, expanding=True
)
```

## Important scope boundary

This is the time-window and leakage-prevention primitive, not a completed
walk-forward backtest. It does not fit or select parameters, run a strategy,
aggregate out-of-sample returns, or account for transaction costs. Those steps
must consume each fold training data and test data separately; no test-window
observation may be used for parameter selection. The current technical-momentum
API is not yet wired to this planner.