# Technical screening v1

The read-only endpoint is:

    GET /api/v1/market-data/screening/technical

Required parameters are trade_date and timezone-aware asof. Optional parameters are
limit (1–200, default 50) and lookback_sessions (60–250, default 120).

The query first bounds each exchange to the requested number of open trading sessions,
then calculates features over the resulting per-instrument rows. It does not scan or
materialize the full history for each request.

Indicators:
- 5- and 20-session close returns.
- 20- and 60-session simple moving averages.
- 14-session RSI using average gains and losses.
- Relative volume against the previous 20 sessions, excluding the current session.
- 14-session average true range as a percentage of close.

The initial score is an explainable heuristic: moving-average structure, 5/20-session
momentum, relative volume, and RSI contribute small positive or negative weights. Each
candidate returns reason codes and risk flags. A stock with fewer than 60 observed bars
or a latest bar older than the requested trade date is marked ineligible and receives
no score. Missing indicator values are not replaced with zero.

Important scope limits:
- The universe comes from the current instrument_master table. This is a current research
  shortlist, not a historical point-in-time universe and not suitable for measuring
  historical strategy performance.
- daily_bars currently stores the latest canonical row per instrument/session. The
  source_asof cutoff prevents later snapshots from being used, but earlier revisions
  overwritten by a later import cannot be reconstructed. Immutable historical bar
  snapshots are required before strict revision-aware backtesting.
- The score is not a trading strategy or buy/sell recommendation. Thresholds require
  out-of-sample evaluation and human approval before any strategy promotion.
