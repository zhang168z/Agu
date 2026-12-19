# Architecture

## Runtime boundaries

Agu is a local-first modular application. The first release uses a single Python API process and a local browser UI. Data ingestion, analytics, and AI orchestration remain separate modules so expensive or untrusted work cannot silently bypass storage and evidence rules.

```text
React UI
   |
   | HTTP / typed JSON
   v
FastAPI application
   |-- configuration and health
   |-- data catalog and provenance
   |-- screening / research services
   |-- backtest service
   |-- job coordinator (bounded concurrency)
   |
   +--> DuckDB (analytical queries; bounded memory/threads)
   +--> Parquet (partitioned market data)
   +--> SQLite (metadata, job state, user preferences)
   |
   +--> provider adapters (optional LLM / external data APIs)
```

## Storage responsibilities

- **Parquet:** canonical normalized historical market datasets, partitioned by dataset and market date where practical. The initial archive helper writes bounded date-range files with Zstandard compression; it does not materialize a full-market copy.
- **DuckDB:** analytical query engine over Parquet and compact local tables. Configure memory limit, temp directory, and thread count explicitly.
- **SQLite:** application metadata, ingestion checkpoints, research run manifests, strategy versions, and user preferences. Do not use it as a high-volume tick store.

## Core data contracts

Initial logical entities:

- canonical instrument master plus append-only timestamped instrument-master source versions
- instruments and listing/delisting status
- append-only point-in-time instrument board/status/listing-date classifications
- exchange trading calendar with append-only source versions
- canonical daily bars, append-only timestamped daily-bar source versions, and adjustment factors
- index daily bars with source snapshot timestamps and bounded import batches
- index daily bars, sector master, sector daily bars, and sector/industry membership with effective dates
- append-only financial statement versions with report periods, announcement timestamps, provider availability timestamps, and source-specific point-in-time reads
- corporate actions and events
- news and announcements with source and publication time
- market breadth and sentiment observations
- immutable, effective-dated price-limit rules with source availability timestamps
- chart samples and user-defined labels
- research runs, evidence items, and strategy versions

Effective dates and publication timestamps are mandatory wherever historical membership or public availability can affect a decision. Instrument and adjustment-factor imports reject stale source snapshots from overwriting newer snapshots. Timestamped instrument-master revisions are retained in instrument_master_versions while instrument_master remains the latest canonical read table; imports without a timezone-aware source_asof are not added to the PIT history. Timestamped daily-bar revisions are retained in daily_bar_versions while daily_bars remains the latest canonical read table. Rows without source_asof remain available in daily_bars but are deliberately excluded from the version history and must not be treated as point-in-time evidence. Index and sector bars also carry source timestamps and reject stale overwrites, but their earlier revisions are not yet retained. Sector membership is effective-dated and carries source availability timestamps. Market breadth, turnover coverage, index regime, and sector rotation queries require a timezone-aware cutoff and exclude records not available by that cutoff. Price-limit rules and instrument classifications are append-only by source/version and selected as-of the decision timestamp; unknown classification inputs fail closed. Daily limit analysis reads only the requested session and each exchange's previous session, not a full-history window. The bounded ladder calculation uses a configurable 2–60 session lookback and reports unresolved streak coverage separately. The experimental market-regime endpoint combines index trend, breadth, and limit-pressure components and exposes component availability rather than imputing missing data. The similar-pattern matcher selects daily-bar and instrument-master versions that were both source-available and ingested by the query-time asof cutoff, and excludes ambiguous same-timestamp payloads. This is a query-time snapshot, not a survivorship-free universe reconstructed for each historical candidate date; historical listing/delisting coverage depends on provider history, and migration does not fabricate old instrument or calendar snapshots. Exchange-calendar corrections are retained in trade_calendar_versions and selected by the query-time asof cutoff. The matcher still does not reconstruct a separate calendar snapshot at each historical candidate date, so this does not by itself establish a survivorship-free historical research universe. A separate event-date universe resolver is available for research workflows: it requires timezone-aware decision cutoffs, applies effective listing/delisting and classification dates, requires unambiguous open-session calendar coverage, and excludes snapshots whose source or ingestion timestamp is after the cutoff. Provider history coverage must still be validated before this resolver is used as proof of a survivorship-free backtest. The technical screening endpoint now consumes the event-date universe and versioned daily-bar snapshots, and carries the historical board/security-status classification into candidate risk flags. Calendar updates are keyed by exchange and trading date; providers must scope corrections and retain their source terms.

## Ingestion and provenance

- Every import has a caller-supplied unique batch ID, source ID, dataset, start/finish time, status, and row count.
- Imports use bounded in-memory chunks and one transaction per batch. A failed batch rolls back data writes and records a failure row; use a new batch ID for a retry.
- Provider checkpoints are scoped by provider, dataset, and optional instrument/scope key. Save a checkpoint only after the corresponding data transaction succeeds.
- Synthetic fixtures exercise idempotency, stale snapshots, failure recording, checkpoint isolation, and Parquet round-trips.
- No provider is enabled by default. Review the provider's license, terms, attribution, rate limits, caching, and redistribution rights before implementation or activation.

## AI boundary

The model provider adapter receives only the minimum task-specific context. It cannot write canonical market data, alter a promoted strategy, or invoke brokerage execution. AI-generated claims are marked as claims until supported by traceable evidence. Sensitive account/holding data is excluded by default.

## Resource controls

- One analytical worker by default; concurrency is configurable and bounded.
- DuckDB memory and threads are explicitly capped.
- Large imports are chunked and checkpointed.
- Queries project only required columns and prune partitions.
- Temporary files live under the configured data volume, never implicitly on the system drive.
- Startup checks report free disk space and configured storage paths; ingestion refuses to start below a safety threshold.

## Testing strategy

1. Pure unit tests for calculations and validation.
2. Contract tests for normalized datasets and API schemas.
3. Time-travel tests proving that records published after a simulated decision timestamp are excluded.
4. Backtest fixtures for T+1, suspensions, price limits, fees, slippage, and unfilled orders.
5. Restart/idempotency tests for ingestion checkpoints.
6. Windows smoke tests on the target machine before declaring local deployment ready.


## Execution and backtesting

The execution primitive in `agu.execution` models configured open-price slippage, tick rounding, commission/minimum commission, transfer fee, sell-side stamp tax, and T+1 sellability through acquisition-date lots. It rejects missing/suspended/zero-volume bars, unknown price-limit rules, one-word limit sessions, and opens at either price limit rather than assuming a fill. This remains a deterministic research assumption: daily OHLCV cannot prove opening-auction queue priority, order-book liquidity, partial fills, or intraday path, and the module is not yet a complete event-driven backtest engine. The separate backtest runner consumes an explicit next-session order schedule, applies the portfolio ledger, marks positions to daily close with stale-price carry-forward, and reports order outcomes, fees, NAV, return, and drawdown. The `agu.backtest_data` adapter now loads versioned daily execution bars, prior closes, classifications, calendars, and price-limit rules, then reconstructs daily limit states. The local `POST /api/v1/backtests/run` endpoint accepts an explicit next-session order schedule and configurable cost assumptions, then returns trade outcomes, coverage counters, equity curve, return, and drawdown. Each load is capped at 1,000 instruments and 250 exchange sessions, with request-size validation before materialization; multi-year runs require a future chunked/checkpointed orchestrator. The `data_asof` cutoff selects realized OHLCV outcome bars; instrument master/status, effective-dated classification, exchange calendar, price-limit rules, and previous-close references are selected at each session's 09:00 Asia/Shanghai cutoff. Missing or ambiguous calendar snapshots fail closed, and master coverage gaps are reported per instrument-session. The explicit-order endpoint does not generate strategy signals; the separate technical-momentum endpoint supplies event-date signals. Complete provider-history coverage and survivorship-free universe validation remain open.
