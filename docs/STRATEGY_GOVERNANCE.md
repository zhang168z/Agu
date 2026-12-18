# Strategy version governance

Schema migration 11 adds immutable `strategy_versions` and append-only
`strategy_version_events`.

Lifecycle:

- `experimental`: a newly created version; no performance claims are implied.
- `validated`: validation evidence meets the configured baseline checks.
- `formal`: a human operator explicitly approves the validated version.
- `rejected`: a human operator rejects an experimental or validated version.
- `retired`: a former formal version is superseded by a newly approved formal version.

Every strategy version stores a strategy identifier, sequential version number,
hypothesis, canonical JSON configuration, SHA-256 code hash, optional parent version,
and creator. Source code itself is not stored in the database.

Validation baseline:
- at least 30 out-of-sample trades;
- at least 3 walk-forward folds, with at least half positive;
- at least 95% data-quality coverage;
- explicit passing flags for look-ahead checks and survivorship-bias controls;
- explicit inclusion of fees/slippage and the A-share price-limit model.

Failed validation remains `experimental` and records failed criteria. Passing
validation only transitions to `validated`; it never promotes a version to `formal`.
Approval requires a separate request with `approved_by` and a non-empty human approval
note. When a new version is approved, the previous formal version is retired in the
same transaction. All state changes are appended as events; prior events are never
overwritten.

Endpoints:

    POST /api/v1/strategies/versions
    GET  /api/v1/strategies/versions
    POST /api/v1/strategies/versions/{strategy_id}/{version}/validate
    POST /api/v1/strategies/versions/{strategy_id}/{version}/approve
    POST /api/v1/strategies/versions/{strategy_id}/{version}/reject
    GET  /api/v1/strategies/versions/{strategy_id}/{version}/events

Important limitation: the current validation evidence is supplied by the caller and
recorded, not independently reproduced by an integrated backtest engine. The baseline
checks are governance gates, not proof of strategy profitability. The API must remain
operator-only; do not expose approval actions as autonomous AI-agent tools. No
automatic order placement or live trading is implemented.