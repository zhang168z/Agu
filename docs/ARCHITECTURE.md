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

- **Parquet:** canonical normalized historical market datasets, partitioned by dataset and market date where practical. Avoid duplicating full datasets for each adjustment mode.
- **DuckDB:** analytical query engine over Parquet and compact local tables. Configure memory limit, temp directory, and thread count explicitly.
- **SQLite:** application metadata, ingestion checkpoints, research run manifests, strategy versions, and user preferences. Do not use it as a high-volume tick store.

Raw source responses and normalized datasets must remain distinguishable. Each ingestion batch records provider, retrieval timestamp, market date range, schema version, row counts, validation results, and hashes where practical.

## Core data contracts

Initial logical entities:

- instruments and listing/delisting status
- exchange trading calendar
- daily bars and adjustment factors
- indices and sector/industry membership with effective dates
- financial statements with announcement/publication timestamps
- corporate actions and events
- news and announcements with source and publication time
- market breadth and sentiment observations
- chart samples and user-defined labels
- research runs, evidence items, and strategy versions

Effective dates and publication timestamps are mandatory wherever historical membership or public availability can affect a decision.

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
