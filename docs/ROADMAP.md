# Delivery roadmap

## Gate 0 — Bootstrap
- [x] Create repository charter and architecture boundaries.
- [x] Add minimal API, injectable settings, health endpoint, and starter tests.
- [x] Add Windows/Linux Python CI matrix and lint/test steps (execution result still pending).
- [ ] Verify Windows 10 runtime and disk layout.

Exit criteria: a clean checkout can install dependencies, start the API, and pass tests without external market-data credentials.

## Gate 1 — Market-data foundation
- [x] Define versioned instrument master and exchange-calendar table contracts.
- [x] Define versioned daily-bar and adjustment-factor table contracts.
- [x] Define provider adapter protocol and source licensing register (no provider enabled pending terms review).
- [ ] Add provider-specific incremental checkpoints and full data-quality report; transactional chunked daily-bar ingestion, duplicate-key upsert, batch provenance, and OHLC validation are implemented.
- [ ] Add Parquet query path; DuckDB initialization now has memory, thread, temp-file, and free-space controls.

Exit criteria: a reproducible small sample import and incremental rerun pass validation without duplicate rows.

## Gate 2 — Market overview
- [ ] Index and breadth overview.
- [ ] Turnover, advance/decline, limit-up/down and market activity metrics.
- [ ] Market regime and daily review with source timestamps.

## Gate 3 — Screening and research
- [ ] Explainable filter pipeline and missing-data gates.
- [ ] Technical and volume/price features.
- [ ] Candidate dossier with evidence links and freshness.
- [ ] AI-assisted synthesis behind an optional provider adapter.

## Gate 4 — Backtesting
- [ ] Point-in-time universe and historical instrument status.
- [ ] T+1, suspensions, price limits, fees, slippage, and unfilled-order model.
- [ ] Out-of-sample and walk-forward evaluation.
- [ ] Strategy versioning and manual promotion gate.

## Gate 5 — Personal chart library
- [ ] Local upload and metadata labeling.
- [ ] Similarity baseline and forward-return windows (5/10/20/60 sessions).
- [ ] Sample-size, selection-bias, and regime breakdown reporting.
- [ ] Explicit user consent before any image or personal context leaves the device.

## Gate 6 — Research agents and scheduled workflows
- [ ] Market, technical, fundamentals, industry/news, capital-flow, and risk roles.
- [ ] Supervisor validates evidence, timestamps, contradictions, and missing inputs.
- [ ] Pre-market, intraday watchlist, post-market, and weekly review jobs.

A gate is complete only when implementation, tests, and evidence are committed. A checklist item is not complete merely because a design document describes it.
