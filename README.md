# Agu — A-share Research & Selection Platform

A local-first research and stock-selection workbench for China's A-share market. The platform is designed for evidence-backed research, reproducible screening and backtesting, and user-controlled learning from chart examples. It is a research tool, not an auto-trading system.

> Status: foundation, market-overview, technical-screening, chart-sample, and strategy-governance capabilities are implemented. The local API includes a rule-based technical-momentum strategy with close-confirmed risk exits, dynamic candidate replacement, periodic portfolio rebalancing, walk-forward out-of-sample evaluation, exit attribution, and annualized risk metrics. Signal generation uses event-date point-in-time snapshots; execution reference inputs (instrument master/status, effective-dated classification, exchange calendar, price-limit rules, and previous-close bars) are selected at each session's 09:00 Asia/Shanghai cutoff. Realized OHLCV outcome bars use the explicit dataset cutoff. Missing or ambiguous calendar snapshots fail closed; missing or ambiguous master snapshots are counted per instrument-session. Each execution-data load is capped at 1,000 instruments and 250 exchange sessions to bound local memory; longer runs require a future chunked/checkpointed runner. Full provider-history coverage, survivorship-free universe validation, corporate actions, and partial/queue-aware fills remain open. Target Windows 10 machine validation and licensed provider adapters remain pending.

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

The initial architecture is modular and local-first. DuckDB creation checks the configured free-space reserve before creating storage paths; memory, worker threads, and temporary-file growth are bounded. Schema v14 includes immutable daily-bar, index-bar, instrument-master, and exchange-calendar source versions, financial-report versions, point-in-time price-limit rules, versioned instrument classifications, ingestion provenance, and provider-scoped incremental checkpoints. Instrument master, trading calendar, adjustment factors, effective-dated classifications, daily bars, index bars, and financial reports support bounded CSV/Parquet imports; financial statements preserve announcement/provider-availability timestamps and immutable revisions, and stale snapshots cannot overwrite newer canonical records. See [reference-data import](docs/REFERENCE_DATA_IMPORT.md), [sector and price-limit import](docs/SECTOR_AND_PRICE_LIMIT_IMPORT.md), and [financial report import](docs/FINANCIAL_REPORT_IMPORT.md). Similar-pattern retrieval now resolves daily bars, instrument metadata, and exchange sessions from versions available by the requested query-time `asof`, rejects ambiguous same-timestamp payloads, and excludes rows ingested after the cutoff. The matcher still does not reconstruct a separate calendar or survivorship-free instrument universe at each historical candidate date. Daily-bar quality checks, Parquet archives, market breadth, index and sector indicators, price-limit summaries, and strategy governance are available. No market data is bundled or downloaded by bootstrap; provider terms must be reviewed before enabling a connector.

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

The API, schema v13 migrations, provider contract, transactional reference/daily/index/sector imports, append-only timestamped daily-bar and instrument-master versions, financial-report versions, source-specific as-of reads, durable checkpoints, quality reports, Parquet archive helpers, point-in-time market breadth/activity, index regime indicators, sector rotation ranking, and price-limit summaries are in place. A React/ECharts market overview dashboard, event-date point-in-time technical screening with historical board/status risk flags, immutable daily-review snapshots, strategy lifecycle with manual promotion, and local chart-sample library are available. Similar-pattern search includes query-cutoff point-in-time 5/10/20/60-session forward-return statistics, non-overlapping-window summaries, and market-regime breakdowns from persisted same-event-date reviews; missing or ambiguous regime snapshots remain unclassified. The technical momentum backtest endpoints use event-date point-in-time screens, configurable signal frequency, close-confirmed stop/trailing/time/trend exits, candidate-based vacant-slot replacement, periodic equal-weight rebalancing, and the T+1 execution engine. Results include strategy-vs-execution reasons, realized exit attribution, annualized risk metrics, benchmark-relative performance (default CSI 300), and transaction-cost sensitivity replay; walk-forward evaluation reports OOS-only results per fold. A strict event-date universe resolver and read-only API are available; complete historical provider coverage, corporate actions, partial/queue-aware fills, deeper fundamental quality and valuation filters, peer normalization, licensed provider adapters, and research-agent workflows remain future implementation gates.

See [docs/HANDOVER.md](docs/HANDOVER.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ROADMAP.md](docs/ROADMAP.md), and [docs/DECISIONS.md](docs/DECISIONS.md).

## Technical momentum backtest API

Use `POST /api/v1/backtests/technical-momentum` with `start_date`, `end_date`, timezone-aware `data_asof`, and `initial_cash`. Optional controls include `max_positions`, `allocation_fraction`, `cash_buffer_fraction`, `minimum_score`, `signal_frequency_sessions`, `lookback_sessions`, `screen_limit`, and the exchange list.

Each screen is evaluated using the versioned market, reference, classification, and calendar data available by 09:00 Asia/Shanghai on the next execution session. The default signal frequency is every five sessions; the runner refuses more than 250 point-in-time screens in one run to bound local compute. Orders use whole lots and a configurable cash reserve, then pass through the T+1, fee, slippage, suspension, and price-limit execution model.

Benchmark comparison is returned by the technical-momentum, explicit-order, and walk-forward endpoints. It reports benchmark return, excess return, beta, tracking error, and information ratio; incomplete benchmark sessions or stale/unpriced strategy NAV suppress the comparison. The default index is `000300.SH`, configurable with `benchmark_index_id`. The dashboard also exposes walk-forward out-of-sample fold metrics and the stitched OOS equity curve, and exports equity curves, trades, exit attribution, cost scenarios, and OOS folds as spreadsheet-safe CSV files. The `POST /api/v1/backtests/technical-momentum/cost-sensitivity` endpoint compares the base execution-cost model with up to five alternatives while reusing the same point-in-time signal schedule and historical execution inputs, replaying each scenario from fresh initial cash.

The technical-momentum strategy is still an experimental research model, not an execution-grade or broker-connected system. It supports close-confirmed risk exits, candidate replacement, periodic equal-weight rebalancing, and retries of unfilled/T+1-blocked exits. Strategy reasons and execution outcomes are reported separately, with realized exit attribution and annualized risk metrics. The walk-forward endpoint reports fixed-parameter out-of-sample fold results; it does not train or optimize parameters. Historical signal replay requires event-time ingestion snapshots; historical backfills ingested after a decision cutoff are not silently treated as if they had been available then. Realized OHLCV outcome bars are selected at `data_asof`; instrument-master, effective-dated classification, exchange-calendar, price-limit-rule, and previous-close references are selected using each execution session's 09:00 Asia/Shanghai cutoff. Missing or ambiguous event-time master/calendar data fails closed or is reported in coverage. Calendar rows unavailable or ambiguous at session pre-open fail closed; missing or ambiguous instrument-master snapshots are counted per instrument-session and excluded. Complete historical provider coverage and survivorship-free universe validation remain open.

## Pattern evaluation API

Use `GET /api/v1/patterns/samples/{sample_id}/similar` with a timezone-aware `asof` parameter. An optional `regime_index_id` selects the benchmark index used by persisted daily-review regime snapshots.

The response preserves statistics for all returned matches and adds a second summary over the highest-similarity non-overlapping windows per instrument. It also reports overlap exclusions, regime coverage, and forward-return summaries grouped by event-date market regime. If multiple benchmark indices have eligible reviews for the same date and no `regime_index_id` is supplied, that date is marked ambiguous rather than assigned a guessed regime.

Forward outcomes use versioned daily bars and exchange-calendar records available and ingested by the query cutoff. Regime labels use persisted same-event-date daily reviews available by that event date's end of day. Missing, conflicting, late, or discontinuous records remain unavailable. Non-overlap filtering reduces duplicate windows but does not guarantee statistical independence or remove similarity-selection bias.

## Disclaimer

Agu provides analytical research support, not personalized investment advice. Market data licensing, provider terms, and applicable laws must be reviewed before production use.


## Local bootstrap (Windows PowerShell)

For the scripted Windows 10 setup, use [the deployment guide](docs/WINDOWS_DEPLOYMENT.md) and, when handing the task to WorkBuddy, the [one-pass deployment runbook](docs/WORKBUDDY_DEPLOYMENT.md):

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\Install-Local.ps1 -DataDirectory "D:\AguData"
.\scripts\Start-Local.ps1
```

The installer checks disk reserves, creates the Python environment, installs the application, builds the dashboard, and configures one worker / two DuckDB threads / a 3 GB memory limit. It does **not** initialize the database or import market data. In a second PowerShell window, run `scripts/Check-Local.ps1`, review the storage plan, then run `scripts/Initialize-Storage.ps1` and type `INITIALIZE` to create the empty schema.

Stop the API before using `scripts/Backup-Local.ps1` or `scripts/Restore-Local.ps1`. Both scripts protect against operating on an open DuckDB file; backups include a SHA-256 sidecar, and restores preserve the pre-restore database.

After storage initialization, normalized provider CSV/Parquet security bars and index bars can be imported with `scripts/Import-Daily-Bars.ps1` and `scripts/Import-Index-Bars.ps1`; see the [daily-bar](docs/DAILY_BAR_IMPORT.md) and [index-bar](docs/INDEX_BAR_IMPORT.md) contracts. Both importers are bounded, transactional, check estimated disk growth, and require timezone-aware source timestamps. An opt-in loopback adapter for a locally operated **FQGate (`>= 2.0.0`)** gateway is also available (disabled by default, raw unadjusted `adjustment="none"` only) via `scripts/Sync-Fqgate.ps1`; see [FQGate provider guide](docs/FQGATE_PROVIDER.md). No licensed data or gateway binary is bundled.

The API binds to `127.0.0.1` only. Do not expose the unauthenticated local administration endpoints to a network.
