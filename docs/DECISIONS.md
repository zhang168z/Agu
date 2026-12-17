# Architecture decision record

## ADR-001 — Local-first, modular monolith for MVP
**Decision:** Start with one local API process and clearly separated modules rather than microservices.

**Reason:** The target computer has limited CPU, memory, and free system-drive space. A modular monolith reduces operational overhead while preserving testable boundaries.

## ADR-002 — DuckDB + Parquet + SQLite
**Decision:** Use Parquet for normalized historical datasets, DuckDB for analytical queries, and SQLite for small mutable application metadata.

**Reason:** This separates columnar market history from transactional job/configuration state and avoids forcing one database to serve incompatible workloads.

## ADR-003 — No automatic trading
**Decision:** The MVP does not connect to brokerage accounts or submit orders.

**Reason:** The product is a research and decision-support workbench. Research results and strategy changes require human review.

## ADR-004 — Point-in-time correctness is a release gate
**Decision:** All historical research and backtests must account for data availability timestamps, effective dates, instrument status, and survivorship.

**Reason:** A high-performing backtest that uses future information is invalid.

## ADR-005 — User data privacy by default
**Decision:** Holdings, trade records, account balances, cost basis, and P&L remain local and are excluded from LLM requests unless the user explicitly opts in.

**Reason:** These records are sensitive and not necessary for general market research.

## ADR-006 — Resource budgets are testable requirements
**Decision:** Disk free-space checks, bounded concurrency, DuckDB memory limits, incremental ingestion, and temporary-file placement are part of acceptance testing.

**Reason:** The target Windows machine has constrained system-drive headroom and 16 GB RAM.
