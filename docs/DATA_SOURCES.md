# Market-data source and licensing register

No external market-data provider is enabled by default. A public API, GitHub client, or downloadable dataset is not automatically licensed for unrestricted collection, storage, derived use, or redistribution.

Before enabling a provider, record and review:

| Field | Required evidence |
|---|---|
| Provider and product | Exact legal/provider name and dataset/API product |
| Terms and license | Current terms URL, license name, and review date |
| Access method | Official API, SDK, licensed export, or other documented method |
| Permitted use | Personal research, commercial use, automated access, retention limits |
| Redistribution | Whether raw data, derived data, screenshots, or reports may be shared |
| Coverage and limits | Exchanges, instruments, history, adjustment rules, rate limits |
| Point-in-time fields | Publication/availability timestamps and revision behavior |
| Operational controls | Credentials location, request throttling, retries, and deletion process |
| Approval | Explicit owner approval and date before enabling the adapter |

## Provider enablement policy

1. Keep credentials outside source control and outside model prompts.
2. Do not scrape websites or bypass access controls, rate limits, or authentication.
3. Do not infer redistribution rights from a repository's open-source license.
4. Preserve source name, source-as-of timestamp, ingestion timestamp, and batch ID.
5. If terms are unclear or point-in-time semantics are insufficient, keep the provider disabled.
6. Validate a small sample and its license before any historical bulk download.

The MarketDataProvider protocol is an integration contract only. It does not activate or endorse any provider.

## Registered provider review: `fqgate` (local loopback V2 gateway)

| Field | Review record |
|---|---|
| Provider and product | `fqgate` — locally operated FQGate desktop gateway (`>= 2.0.0`), companion open-source AI layer [fqgate/FQGate-agent](https://github.com/fqgate/FQGate-agent) |
| Terms and license | `FQGate-agent` is `AGPL-3.0-only` with Section 7(b) attribution notice; the compiled `FQGate.exe` binary carries its own bundled terms. Agu interacts solely over the documented loopback HTTP V2 API and copies no AGPL source code. |
| Access method | Loopback HTTP V2 API (`http://127.0.0.1:17281/v2/...`, proxy bypassed). Non-loopback, HTTPS, and credentialed URLs are rejected. |
| Permitted use | Personal local market research through the user's own FQGate instance. Disabled by default (`AGU_FQGATE_ENABLED=false`); requires explicit opt-in. |
| Redistribution | Prohibited; raw and derived market data stay local. Output displays retain attribution: `数据来自“[FQGate-免费本地同花顺数据源](https://github.com/fqgate/FQGate-agent)”`. |
| Coverage and limits | Verified against live FQGate `v2.0.8`: `XSHG` (`.SH`), `XSHE` (`.SZ`), and `XBEI` (`.BJ`) are supported for bars, quotes, search, and instrument catalogs. Bare 6-digit codes are rejected. Shanghai indices use FQGate Tonghuashun index codes (`000001.SH`→`1A0001`, `000016.SH`→`1B0016`, `000300.SH`→`1B0300`, `000688.SH`→`1B0688`, `000852.SH`→`1B0852`, `000905.SH`→`1B0905`); unmapped index codes fail closed. Trading-day calendar queries support `SH` and `SZ` only (`XBEI` returns `unsupported_capability`). Free-tier Tonghuashun quotes require 1 security per request (`AGU_FQGATE_QUOTE_BATCH_SIZE=1`). |
| Point-in-time fields | Daily and index bar requests always send `adjustment="none"` (raw unadjusted OHLCV). `source_asof` records the HTTP response UTC timestamp (or explicit timezone-aware publication timestamp when supplied) and is never backdated to `trade_date`. Instrument catalog responses omit `list_date`/`delist_date`, stored honestly as `NULL`. No verified adjustment convention is registered for `fqgate`. |
| Operational controls | Bounded to 1,000 instruments per sync run, market-grouped quote batching (default 1/req), configurable request throttling (`AGU_FQGATE_MIN_INTERVAL_MS`), and bounded retries (`AGU_FQGATE_MAX_RETRIES`). FQGate binaries expire 30 days after build date and must be updated by the user. |
| Approval | Owner requested integration on 2026-12-26 and upgraded local FQGate to `v2.0.8`; runtime ingestion remains disabled by default unless explicitly opted in. |
