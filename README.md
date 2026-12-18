# Agu — A-share Research & Selection Platform

A local-first research and stock-selection workbench for China's A-share market. The platform is designed for evidence-backed research, reproducible screening and backtesting, and user-controlled learning from chart examples. It is a research tool, not an auto-trading system.

> Status: foundation and the first market-overview capabilities are implemented. Schema v11 covers instrument/reference data, append-only daily-bar source versions, financial-report versions, index bars, and effective-dated sector membership. The four-way Ubuntu/Windows × Python 3.12/3.13 CI matrix passes. Target Windows 10 machine validation, licensed provider adapters, and the remaining product gates are still pending.

## Product principles

1. **Evidence before conclusions** — every material research claim should carry source, timestamp, data scope, and freshness.
2. **Point-in-time correctness** — prevent look-ahead bias, survivorship bias, and publication-time leakage in screening and backtests.
3. **Human control** — AI may research and propose; strategy promotion and any consequential action require explicit human approval.
4. **No broker execution** — no automatic order placement or trading credentials in the MVP.
5. **Privacy by default** — holdings, account balances, trade history, cost basis, and P&L stay local and are not sent to model providers unless the user explicitly opts in.
6. **Resource-aware local operation** — incremental ingestion, partitioned Parquet, narrow-column reads, bounded concurrency, and explicit disk/memory budgets.
7. **Reproducibility** — version data snapshots, research runs, strategy definitions, and evaluation results.

## Target environment

The initial deployment target is Windows 10 x64 on a modest 4-core / 16-GB-RAM computer. The application must remain useful without a locally hosted large language model or a discrete GPU. LLM calls are optional and isolated behind provider adapters.

## Planned architecture

- **Web UI:** React + TypeScript + Vite + ECharts.
- **Application/API:** Python + FastAPI; typed request/response contracts.
- **Storage:** DuckDB for analytical queries, Parquet for partitioned historical data, SQLite for lightweight application metadata and job state.
- **Research orchestration:** explicit, auditable workflow steps; model providers are adapters, not sources of truth.
- **Testing:** unit tests, data-contract tests, point-in-time tests, deterministic backtest fixtures, and end-to-end smoke tests.

The initial architecture is modular and local-first. A component is added only when it has a clear responsibility and testable contract. DuckDB creation checks the configured free-space reserve before creating storage paths; memory, worker threads, and temporary-file growth are bounded. The versioned schema (currently v6) defines instrument master, trading calendar, daily bars, adjustment factors, index daily bars, sector master, effective-dated sector membership, sector daily bars, immutable point-in-time price-limit rules, versioned instrument board/status/listing-date classifications, ingestion-batch provenance, and provider-scoped incremental checkpoints. Reference datasets and daily bars support bounded transactional imports; stale instrument/adjustment snapshots cannot overwrite newer records. Daily-bar quality checks and atomic Zstandard Parquet date-range archives are available, with synthetic round-trip tests. No market-data provider is enabled until its terms are reviewed. The API exposes a read-only storage plan endpoint, explicit database initialization, market-data row-count summary, bounded daily-bar queries, and point-in-time advance/decline breadth, turnover coverage and matched-session turnover expansion, index daily bars and trend/risk indicators, sector rotation rankings, and point-in-time daily limit-up/down summaries with explicit unknown/coverage counts, an experimental market-regime score combining index trend, breadth, and limit pressure, and a bounded limit-ladder endpoint with first-to-second-board promotion statistics; application startup does not create the database. Daily-bar ingestion is transactional, bounded by chunk size, idempotent by instrument/date key, rejects invalid OHLC values, and prevents older source snapshots from overwriting newer ones. No market data is bundled or downloaded by the bootstrap.

## MVP delivery sequence

1. **Foundation:** repository conventions, configuration, health checks, bounded storage connection, logging, and CI.
2. **Data foundation:** instrument master, trading calendar, daily bars, adjustment factors, provenance, incremental ingestion, and data-quality checks.
3. **Market overview:** first version of breadth, turnover coverage, index trend/risk indicators, and effective-dated sector rotation is implemented; limit-up/down observations, broader market regime, and daily review remain.
4. **Screening and research:** explainable filters, technical/volume-price features, candidate dossiers, and evidence-linked reports.
5. **Backtesting:** point-in-time universe, T+1, suspensions, price limits, fees, slippage, unfilled orders, out-of-sample and walk-forward evaluation.
6. **Personal chart library:** user-uploaded chart examples, similarity retrieval, forward-return statistics, and explicit consent boundaries.
7. **Agent workflows:** market, technical, fundamentals, industry/news, capital-flow, and risk research with a supervising evidence validator.

## Non-goals for the first release

- Automated brokerage login or order execution.
- Running a large language model locally on the target GPU.
- Full-market tick/minute data storage by default.
- Treating model-generated narratives or third-party scores as verified facts.
- Promoting experimental strategies automatically.

## Resource and data safety gates

- Establish available disk space before ingestion; never silently fill the system drive.
- Set DuckDB memory and thread limits explicitly; cap concurrent workers.
- Prefer incremental updates and partition pruning over full reloads.
- Keep raw source payloads, normalized data, and derived features logically separate.
- Record source, retrieval time, market date, publication time (when applicable), schema version, and content hash.
- Missing or stale critical data must block a candidate or backtest rather than be hidden by a composite score.
- Backtests must use information available at the simulated decision time.

## Frontend development

The React/Vite dashboard lives in `frontend/`. Start the API on `127.0.0.1:8000`, then run `npm install` and `npm run dev` from that directory. Vite proxies `/api` requests to the local API. The production bundle is created with `npm run build` and is served by FastAPI at `/` when `frontend/dist/index.html` exists. Set `AGU_WEB_DIST_DIR` when the bundle is stored elsewhere.

## Development

The API, schema v9 migrations, provider contract, transactional reference/daily/index/sector imports, append-only timestamped daily-bar and financial-report versions, source-specific as-of reads, durable checkpoints, quality reports, Parquet archive helpers, point-in-time market breadth/activity, index regime indicators, and sector rotation ranking are in place. A React/ECharts market overview dashboard, explainable technical-screening endpoint, and consolidated on-demand daily-review endpoint, and immutable daily-review snapshot history, and an append-only strategy lifecycle with manual promotion are available. The local chart-sample library supports explicit user feedback and nearest-neighbour OHLCV shape retrieval for linked daily samples. Licensed provider adapters, historical point-in-time universe snapshots, deeper fundamental quality and valuation filters, peer normalization, forward-return validation, backtesting, and research-agent workflows remain future implementation gates.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ROADMAP.md](docs/ROADMAP.md), and [docs/DECISIONS.md](docs/DECISIONS.md).

## Disclaimer

Agu provides analytical research support, not personalized investment advice. Market data licensing, provider terms, and applicable laws must be reviewed before production use.


## Local bootstrap (Windows PowerShell)

1. Create and activate a virtual environment:
   `py -3.13 -m venv .venv`
   `.\.venv\Scripts\Activate.ps1`
2. Install the application and development tools:
   `python -m pip install --upgrade pip`
   `python -m pip install -e ".[dev]"`
3. Copy `.env.example` to `.env`. Before initializing storage, set `AGU_DATA_DIR` to the chosen data volume after checking the physical-disk layout.
4. Build the local dashboard from `frontend/` with `npm install` and `npm run build`.
5. Start the API bound to loopback only:
   `uvicorn agu.main:app --host 127.0.0.1 --port 8000`
6. Open `http://127.0.0.1:8000/` for the dashboard. Review `GET /api/v1/system/storage/plan`. Only after the displayed path and free-space reserve are correct, call `POST /api/v1/system/storage/initialize`.

The API does not create the database at startup. Keep it bound to `127.0.0.1`; do not expose the unauthenticated local administration endpoints to a network.
