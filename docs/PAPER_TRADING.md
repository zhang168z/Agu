# Paper Trading & Risk Control

Phase 6 adds schema version `17` (`paper_accounts`, `paper_positions`,
`paper_orders`), `src/agu/paper_trading.py`, and `/api/v1/paper-trading/*`.

## Guarantees

- **No broker connection**: strictly local simulated ledger in DuckDB.
- **A-share execution rules**:
  - Buy quantity must be a multiple of 100.
  - Partial sell must be a multiple of 100 (full exit allowed for odd lots).
  - **T+1**: selling shares bought on or after the order `trade_date` is rejected
    with `t_plus_1_sell_restriction`.
- **Pre-trade risk checks**:
  - Sufficient cash including commission & transfer fee.
  - Single-position weight cap (`max_single_position_pct`, default `25%`).
  - Total exposure cap (`max_total_exposure_pct`, default `90%`).
- **Full audit log**: both `filled` and `rejected` orders are persisted with
  exact fees, realized PnL, strategy reference, and notes.
