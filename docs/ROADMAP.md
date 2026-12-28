# Delivery roadmap

## Gate 0 — Bootstrap
- [x] Create repository charter and architecture boundaries.
- [x] Add minimal API, injectable settings, health endpoint, and starter tests.
- [x] Add Windows/Linux Python CI matrix and lint/test steps.
- [ ] Verify Windows 10 runtime and disk layout.

Exit criteria: a clean checkout can install dependencies, start the API, and pass tests without external market-data credentials.

## Gate 1 — Market-data foundation
- [x] Define versioned instrument master, exchange-calendar, daily-bar, and adjustment-factor contracts.
- [x] Preserve append-only adjustment-factor revisions with source/ingestion timestamps and deterministic payload hashes.
- [x] Add provider-scoped point-in-time adjustment-factor history reads with dual source/ingestion cutoffs and fail-closed conflict handling.
- [x] Add bounded, transactional, idempotent imports for instrument, calendar, adjustment-factor, and daily-bar records.
- [x] Preserve timestamped daily-bar and instrument-master source revisions in append-only version tables; keep unknown-asof rows out of point-in-time history.
- [x] Preserve timestamped exchange-calendar revisions in an append-only version table and select sessions by query-time asof.
- [x] Add source-specific as-of daily-bar reads that exclude conflicting latest source timestamps instead of guessing.
- [x] Add append-only financial-report versions with announcement/provider-availability cutoffs and conflict-aware as-of reads.
- [x] Add bounded CSV/Parquet financial-report imports with timezone validation, atomic rollback, and Windows CLI wrappers.
- [x] Add bounded CSV/Parquet imports for instrument master, exchange calendar, adjustment factors, and effective-dated instrument classifications.
- [x] Add provider-scoped durable checkpoints and point-in-time source snapshot protection for instrument/adjustment data.
- [x] Add deterministic daily-bar quality report and compressed Parquet date-range archive/query helpers.
- [x] Add synthetic fixtures for reference imports, checkpoint isolation, quality checks, and Parquet round-trip.
- [x] Define a versioned provider-specific adjustment-convention registry and evidence gate; persist append-only DuckDB revisions with dual ingestion/review as-of cutoffs and fail-closed ambiguity handling.
- [x] Add opt-in loopback FQGate V2 adapter (raw unadjusted OHLCV, disabled by default, checkpointed incremental sync, gap repair, and coverage/conflict audit).
- [ ] Complete live Windows FQGate sync, full-market coverage verification, and terms/convention review for additional providers.
- [ ] Validate the complete bootstrap/import/archive workflow on the target Windows 10 machine.

Gate 1 automated exit criteria are met on CI; provider licensing review and target-machine verification remain open.

## Gate 2 — Market overview
- [x] Add point-in-time advance/decline breadth calculation and read-only API.
- [x] Add versioned index daily-bar storage/import contract and bounded read API.
- [x] Add point-in-time turnover activity with explicit coverage ratio.
- [x] Add effective-dated sector membership, sector daily bars, and point-in-time 5/20-session sector rotation ranking.
- [x] Define point-in-time price-limit rule contracts, immutable rule-version storage, daily-OHLC limit states, and session-based limit-up streak calculation.
- [x] Add immutable point-in-time instrument board/status/listing-date classification imports and market-wide daily limit summary API.
- [x] Add bounded CSV/Parquet price-limit rule import with immutable source-attributed rule versions.
- [ ] Validate licensed exchange-rule sources and historical security-classification coverage.
- [x] Add immutable source-revision history for adjustment factors, sector master, sector membership, and sector daily bars, including legacy surviving-row backfill and dual source/ingestion-time sector rotation reads.
- [x] Add daily market-wide limit-up/down, one-word board, touch-but-unsealed counts, and explicit known/unknown coverage.
- [x] Add session-based board-height ladder and first-to-second-board promotion statistics with explicit unknown-streak coverage.
- [x] Add matched-universe, point-in-time turnover expansion with explicit prior-session and turnover coverage.
- [ ] Add daily sentiment-cycle metrics and failed-breakout breadth using accurately named daily-OHLC proxies.
- [x] Add experimental point-in-time market regime scoring from index trend, breadth, and price-limit pressure.
- [x] Add an on-demand consolidated daily-review API with component coverage warnings.
- [x] Persist daily review reports with component-level source timestamps and immutable report versions.

Breadth uses only bars with a non-null source timestamp available at the requested cutoff. The observed count is not a full historical-universe coverage denominator: suspended instruments and missing historical membership are not inferred.

## Gate 3 — Screening and research
- [x] Add bounded technical indicators (5/20-session returns, SMA20/60, RSI14, relative volume20, ATR14).
- [x] Add explainable rule-based ranking, history-completeness gates, and a read-only technical screening API.
- [x] Add a strict event-date universe resolver using versioned instrument master, effective-dated classifications, and exchange-calendar snapshots with source/ingestion cutoffs.
- [x] Integrate the event-date resolver into the technical screening API, using versioned bars, master, classification, and calendar data.
- [x] Integrate the event-date resolver into execution-aware technical backtesting.
- [ ] Validate complete historical provider coverage and survivorship-free universe coverage before claiming unbiased results.
- [x] Add point-in-time TTM revenue/profit/cash-flow and core balance-sheet ratio snapshot.
- [x] Add point-in-time fundamental quality risk flags for negative profit/equity, high leverage, weak cash conversion, material revenue/profit contraction, and stale reports.
- [ ] Add point-in-time valuation multiples, sector/peer normalization, and volume/price pattern filters.
- [ ] Candidate dossier with evidence links and freshness.
- [ ] AI-assisted synthesis behind an optional provider adapter.

## Gate 4 — Backtesting
- [x] Resolve event-time instrument master/status, effective-dated classification, exchange calendar, price-limit rules, and previous-close references at each session's pre-open cutoff; report missing/ambiguous master-session coverage.
- [x] Add a conservative opening-price execution primitive with configurable fees/slippage, a T+1 lot ledger, and fail-closed handling of missing bars, suspensions, unknown limits, and limit-locked opens.
- [x] Add an event-driven runner for explicit next-session order schedules, T+1 ledger execution, cash/position constraints, daily NAV, fees, fill rate, drawdown, and stale marks.
- [x] Load versioned daily execution bars, prior closes, exchange calendars, classifications, and price-limit rules into the execution model with explicit coverage counters.
- [x] Expose the explicit-order backtest runner through a local API endpoint returning trades, daily NAV, fees, drawdown, coverage warnings, and modelling assumptions.
- [x] Bound each backtest data load to 1,000 instruments and 250 exchange sessions to prevent unbounded local-memory materialization.
- [x] Integrate a rule-based technical momentum strategy with event-date point-in-time screens, configurable signal frequency, risk gates, cash/lot sizing, and the event-driven execution engine.
- [x] Add close-confirmed fixed/trailing stop, maximum-holding, and moving-average trend exits with persistent retry attribution.
- [x] Add point-in-time candidate replacement and periodic equal-weight portfolio target rebalancing, preserving T+1 and cash constraints.
- [x] Add leakage-safe fixed-parameter walk-forward out-of-sample execution and stitched OOS return/drawdown.
- [x] Add strategy-vs-execution reason reporting, realized exit attribution, and annualized return/volatility, Sharpe, and Calmar metrics with stale-NAV suppression.
- [ ] Add convention-gated adjusted OHLCV with provider-specific fixtures and lineage metadata.
- [ ] Add corporate-action-aware positions/returns and partial/queue-aware fills.
- [x] Append-only strategy versions, validation evidence, and explicit manual promotion/rejection gate.


Historical signal replay requires event-time ingestion snapshots; a backfill imported after the decision cutoff is deliberately excluded. The technical-momentum research strategy now supports close-confirmed risk exits, candidate replacement, and periodic equal-weight rebalancing. Its walk-forward evaluation uses training sessions for indicator warmup only, resets cash for each fold, and reports OOS-only metrics; it does not fit or optimize strategy parameters. Realized OHLCV bars use the dataset cutoff; previous-close versions used for limit checks use each session's 09:00 Asia/Shanghai cutoff. Instrument-master, effective-dated classification, exchange-calendar, price-limit-rule, and previous-close references now use each execution session's 09:00 Asia/Shanghai cutoff. Realized OHLCV outcome bars remain selected at the dataset cutoff. Complete provider coverage and survivorship-free historical-universe validation remain open.

## Gate 5 — Personal chart library
- [x] Local chart image upload, metadata, preferred/rejected/neutral feedback, and private local retrieval.
- [x] Normalized OHLCV signatures and bounded nearest-neighbor retrieval for linked daily chart samples.
- [x] Descriptive 5/10/20/60-session close-to-close forward-return summaries using query-cutoff point-in-time bar/calendar versions; fail closed on calendar gaps and disclose non-executable/data-lineage caveats.
- [x] Add per-horizon sample counts, greedy non-overlapping-window summaries, and persisted event-date market-regime breakdowns; disclose remaining similarity-selection bias and incomplete regime coverage.
- [ ] Explicit user consent before any image or personal context leaves the device.

## Gate 6 — Research agents and scheduled workflows
- [x] Deterministic Fact Pack evidence engine (`src/agu/research_agents.py`) and optional OpenAI-compatible Magpie LLM review adapter (`src/agu/llm_magpie.py`).
- [x] Authoritative handover & operations guide (`docs/HANDOVER.md`).
- [ ] Market, technical, fundamentals, industry/news, capital-flow, and risk roles (expanded LLM debate).
- [ ] Supervisor validates evidence, timestamps, contradictions, and missing inputs.
- [ ] Pre-market, intraday watchlist, post-market, and weekly review jobs.

## Phase 1–4 Workbench Enhancements (Completed)
- [x] Phase 1: Decoupled trade date vs `asof` mode (latest snapshot vs strict PIT), sample-pool coverage badge (`<20%`), two-layer board classification (`inferred_code_rule` + `agu_master_rules`).
- [x] Phase 2: Scanner liquidity floor & risk flags, sentiment proxies & sector turnover share, lot-level FIFO T+1 paper trading (STAR 200-share min), R-multiple position size calculator.
- [x] Phase 3: SQLite WAL metadata store (`agu_meta.sqlite3`) separating mutable operational state from DuckDB, `/api/v1/workbench/*` APIs, and 6-module workflow sidebar.
- [x] Phase 4: Trade journal tagging & win-rate/profit-factor attribution API, AI architecture documentation, and `docs/HANDOVER.md`.

A gate is complete only when implementation, tests, and evidence are committed. A checklist item is not complete merely because a design document describes it.
