# Agu — A-share Research & Selection Platform

A local-first research and stock-selection workbench for China's A-share market. The platform is designed for evidence-backed research, reproducible screening and backtesting, and user-controlled learning from chart examples. It is a research tool, not an auto-trading system.

> Status: foundation and first market-overview capabilities are implemented. Schema v13 adds append-only instrument-master and exchange-calendar source versions. Similar-pattern matching now selects immutable bar, instrument, and exchange-calendar snapshots available by the query-time `asof` cutoff. Schema migration does not backfill instrument or calendar history; timestamped reference and calendar data must be imported after upgrade. A strict event-date universe resolver and read-only API are now implemented, but full provider history and backtest integration are still required before claiming survivorship-free coverage. Main-branch CI has passed with the conservative execution primitive, T+1 lot ledger, event-driven explicit-order runner, and versioned execution-data loader. The API also exposes `POST /api/v1/backtests/technical-momentum`: a rule-based buy-and-hold baseline that generates each signal from event-date snapshots at 09:00 Asia/Shanghai before the next session open, then sends fixed-lot orders through the existing execution engine. Screens run weekly by default and are capped at 250 per run; the baseline does not implement exits or rebalancing. Historical signal replay requires timestamped source and ingestion versions available by each decision cutoff; later backfills are intentionally excluded. Full historical universe coverage, corporate actions, partial/queue-aware fills, and out-of-sample/walk-forward validation remain open. Target Windows 10 machine validation and licensed provider adapters remain pending.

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

The initial architecture is modular and local-first. DuckDB creation checks the configured free-space reserve before creating storage paths; memory, worker threads, and temporary-file growth are bounded. Schema v13 includes immutable daily-bar, instrument-master, and exchange-calendar source versions, financial-report versions, point-in-time price-limit rules, versioned instrument classifications, ingestion provenance, and provider-scoped incremental checkpoints. Reference datasets and daily bars use bounded transactional imports; stale snapshots cannot overwrite newer canonical records. Similar-pattern retrieval now resolves daily bars, instrument metadata, and exchange sessions from versions available by the requested query-time `asof`, rejects ambiguous same-timestamp payloads, and excludes rows ingested after the cutoff. The matcher still does not reconstruct a separate calendar or survivorship-free instrument universe at each historical candidate date. Daily-bar quality checks, Parquet archives, market breadth, index and sector indicators, price-limit summaries, and strategy governance are available. No market data is bundled or downloaded by bootstrap; provider terms must be reviewed before enabling a connector.

## MVP delivery sequence

1. **Foundation:** repository conventions, configuration, health checks, bounded storage connection, logging, and CI.
2. **Data foundation:** instrument master, trading calendar, daily bars, adjustment factors, provenance, incremental ingestion, and data-quality checks.
3. **Market overview:** breadth, turnover coverage, index trend/risk indicators, sector rotation, daily limit-up/down summaries, market-regime scoring, and immutable daily-review snapshots are implemented.
4. **Screening and research:** explainable filters, technical/volume-price features, candidate dossiers, and evidence-linked reports.
5. **Backtesting:** point-in-time universe, T+1, suspensions, price limits, fees, slippage, unfilled orders, out-of-sample and walk-forward evaluation.
6. **Personal chart library:** user-uploaded chart examples, similarity retrieval, query-cutoff point-in-time 5/10/20/60-session forward-return statistics, overlap-controlled summaries, persisted event-date market-regime breakdowns, and explicit consent boundaries are implemented.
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

The API, schema v13 migrations, provider contract, transactional reference/daily/index/sector imports, append-only timestamped daily-bar and instrument-master versions, financial-report versions, source-specific as-of reads, durable checkpoints, quality reports, Parquet archive helpers, point-in-time market breadth/activity, index regime indicators, sector rotation ranking, and price-limit summaries are in place. A React/ECharts market overview dashboard, event-date point-in-time technical screening with historical board/status risk flags, immutable daily-review snapshots, strategy lifecycle with manual promotion, and local chart-sample library are available. Similar-pattern search includes query-cutoff point-in-time 5/10/20/60-session forward-return statistics, non-overlapping-window summaries, and market-regime breakdowns from persisted same-event-date reviews; missing or ambiguous regime snapshots remain unclassified. The technical momentum backtest endpoint uses event-date point-in-time screens, a configurable weekly signal frequency, risk gates, cash buffers, and the existing T+1 execution engine; its current baseline is buy-and-hold without exits. A strict event-date universe resolver and read-only API are available; complete historical provider coverage, exits/rebalancing, corporate actions, partial/queue-aware fills, out-of-sample evaluation, deeper fundamental quality and valuation filters, peer normalization, licensed provider adapters, and research-agent workflows remain future implementation gates.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ROADMAP.md](docs/ROADMAP.md), and [docs/DECISIONS.md](docs/DECISIONS.md).

## Technical momentum backtest API

Use `POST /api/v1/backtests/technical-momentum` with `start_date`, `end_date`, timezone-aware `data_asof`, and `initial_cash`. Optional controls include `max_positions`, `allocation_fraction`, `cash_buffer_fraction`, `minimum_score`, `signal_frequency_sessions`, `lookback_sessions`, `screen_limit`, and the exchange list.

Each screen is evaluated using the versioned market, reference, classification, and calendar data available by 09:00 Asia/Shanghai on the next execution session. The default signal frequency is every five sessions; the runner refuses more than 250 point-in-time screens in one run to bound local compute. Orders use whole lots and a configurable cash reserve, then pass through the T+1, fee, slippage, suspension, and price-limit execution model.

This is an experimental buy-once/hold baseline, not a complete portfolio strategy: it does not sell, rebalance, or retry unfilled entries. Historical signal replay requires event-time ingestion snapshots; historical backfills ingested after a decision cutoff are not silently treated as if they had been available then. Realized OHLCV outcome bars are selected at `data_asof`; instrument-master, effective-dated classification, exchange-calendar, price-limit-rule, and previous-close references are selected using each execution session's 09:00 Asia/Shanghai cutoff. Missing or ambiguous event-time master/calendar data fails closed or is reported in coverage. Calendar rows unavailable or ambiguous at session pre-open fail closed; missing or ambiguous instrument-master snapshots are counted per instrument-session and excluded. Complete historical provider coverage and survivorship-free universe validation remain open.

## Pattern evaluation API

Use `GET /api/v1/patterns/samples/{sample_id}/similar` with a timezone-aware `asof` parameter. An optional `regime_index_id` selects the benchmark index used by persisted daily-review regime snapshots.

The response preserves statistics for all returned matches and adds a second summary over the highest-similarity non-overlapping windows per instrument. It also reports overlap exclusions, regime coverage, and forward-return summaries grouped by event-date market regime. If multiple benchmark indices have eligible reviews for the same date and no `regime_index_id` is supplied, that date is marked ambiguous rather than assigned a guessed regime.

Forward outcomes use versioned daily bars and exchange-calendar records available and ingested by the query cutoff. Regime labels use persisted same-event-date daily reviews available by that event date's end of day. Missing, conflicting, late, or discontinuous records remain unavailable. Non-overlap filtering reduces duplicate windows but does not guarantee statistical independence or remove similarity-selection bias.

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
