# Transaction-Cost Sensitivity

The `POST /api/v1/backtests/technical-momentum/cost-sensitivity` endpoint evaluates the technical-momentum strategy under the request's base execution-cost configuration and up to five alternative scenarios.

Each scenario may override commission rate, minimum commission, stamp-tax rate, transfer-fee rate, and slippage basis points. Unspecified fields inherit the base request values. The response includes the base case, effective cost assumptions for each scenario, the full backtest metrics, the fee delta, and the total-return delta in percentage points.

The signal schedule, candidate queue, execution bars, and point-in-time risk-exit observations are generated/loaded once and reused for every scenario. Each replay starts from the same initial cash and a fresh portfolio ledger; scenarios do not inherit holdings or cash from one another. This avoids repeatedly querying or materializing the historical data while allowing execution costs to affect fills, affordability, and resulting portfolio paths.

This is sensitivity analysis, not an optimization routine. It does not select a preferred cost model, infer future costs, or guarantee actual broker fills. The current implementation compares cost assumptions while holding the strategy parameters and historical input snapshots fixed.
