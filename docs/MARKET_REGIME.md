# Market regime v1

The first regime endpoint is an explicitly experimental, deterministic heuristic. It is
not an autonomous buy/sell signal and does not claim to identify the full sentiment cycle.

It combines three independently reported components:

- **Index trend:** +1 when the selected index is above its available moving averages,
  -1 when below, and 0 when mixed. No data or insufficient history contributes nothing.
- **Market breadth:** +1 when the advance ratio is at least 60%, -1 at or below 40%,
  and 0 between those thresholds. Missing breadth contributes nothing.
- **Price-limit pressure:** available only when the classified daily-bar coverage is at
  least 50%. It contributes +1 when at least two limit-ups are present and limit-ups
  are at least twice limit-downs; -1 for the reverse; otherwise 0.

At least two components must be available. Otherwise the phase is insufficient_data and
the score is null. With sufficient components, the score maps to risk_off (<= -2),
weak (-1), neutral (0), strong (1), or hot (>= 2). The reported component count and
coverage make missing inputs visible; no missing component is imputed as neutral.

The regime v1 score does not yet incorporate the separately exposed first-board promotion
and board-height ladder. Failed-breakout counts, intraday seal strength, and turnover
expansion remain outside this version; those require complete point-in-time observations
and/or licensed intraday data. Thresholds are
versioned heuristics and must be evaluated against historical out-of-sample periods
before being used in any strategy.
