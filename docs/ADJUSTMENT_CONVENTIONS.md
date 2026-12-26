# Provider-specific adjustment conventions

## Status and safety boundary

This document defines the contract required before Agu may turn an imported adjustment factor into adjusted prices or returns. It does not assert that any current provider's factor convention has been verified.

An imported `adj_factor` is an opaque, provider-scoped numeric observation until a convention is registered and independently validated. Positive values, stable history, or a plausible-looking chart do not establish whether the factor should be multiplied, divided, inverted, or normalized to a particular date. The application MUST NOT infer those semantics.

Only a convention with status `verified` may be selected by an adjustment calculation. `unverified`, `rejected`, missing, expired, or ambiguous conventions MUST fail closed. There must be no implicit default convention.

## Convention record

A convention registry entry is immutable once used by a calculation. A change to its interpretation creates a new version; it must not rewrite the meaning of historical calculations.

The logical record contains:

| Field | Requirement |
|---|---|
| `provider_id` | Exact provider/source identifier used by factor imports; no cross-provider mixing. |
| `convention_id` | Stable machine-readable identifier for the provider's factor definition. |
| `version` | Positive, immutable convention version. |
| `factor_semantic_type` | Explicit meaning of the source value, such as price-adjustment ratio, share-adjustment ratio, or opaque/unsupported. Opaque values cannot drive arithmetic. |
| `direction` | Explicitly describes the ratio direction and the numerator/denominator dates. It must not be inferred from the name `adj_factor`. |
| `normalization_method` | Provider-documented normalization rule, including any rescaling or rebasing behavior. |
| `basis_date` | Explicit anchor date or a documented rule for resolving the anchor for a given factor series. |
| `effective_from`, `effective_to` | Date interval during which this convention version applies; boundaries are inclusive and non-overlapping for a provider/convention selection. |
| `evidence` | Official documentation URL or durable document identifier, document/version date, and the exact section/table supporting the definition. |
| `validation_fixture_set` | Versioned fixture identifier covering representative corporate actions and unaffected sessions. |
| `status` | One of `unverified`, `verified`, or `rejected`; new entries start as `unverified`. |
| `reviewed_at`, `reviewer` | Review timestamp and accountable reviewer identity/role. |
| `notes` | Optional bounded explanation of known limitations; never a substitute for evidence. |

A provider's license/terms approval is necessary for ingestion but is not evidence of factor arithmetic. Keep provider terms and adjustment conventions as separate contracts.

## Executable eligibility contract

The current implementation provides an immutable Python contract in
`agu.adjustment_conventions.AdjustmentConvention` and a fail-closed resolver
in `resolve_verified_adjustment_convention`. New records default to
`unverified`; verified records require a timezone-aware review timestamp and
reviewer. Resolution requires an exact provider/convention match, an effective
trade date, and a review timestamp visible at the requested as-of cutoff.
Missing and ambiguous matches raise `LookupError`.

This first implementation is an in-memory eligibility contract, not yet a
durable database registry or a price-adjustment engine. It deliberately does
not execute a factor formula. The roadmap registry item remains open until
versioned persistence, migration/constraints, and the operational review
workflow are implemented and tested. No provider convention is currently
registered as verified.

## Required mathematical definition

A verified convention must state an unambiguous function for converting the source factor observations into a price multiplier between two dates. In conceptual form:

```text
price_multiplier(provider, convention_version, trade_date, target_date)
    -> positive decimal
```

The evidence and fixture set must establish the exact ratio orientation, normalization anchor, and treatment of dates before and after corporate actions. The function must be deterministic for a fixed provider, convention version, factor history, and target date.

The implementation must not hard-code a universal `factor[t] / factor[T]` or `factor[T] / factor[t]` rule. The correct expression is provider-specific and remains unavailable until verified.

## Calculation boundaries

1. Preserve raw OHLCV and imported factor history unchanged. Adjusted values are derived outputs with explicit provider, convention version, target/basis date, factor-history cutoff, price-bar cutoff, and calculation version.
2. Calculate adjusted OHLC consistently across open, high, low, and close using the verified price multiplier. Enforce OHLC invariants after calculation; reject non-positive, missing, conflicting, or out-of-range inputs.
3. Do not automatically transform volume. A volume/share multiplier requires its own documented semantic rule and validation evidence. If absent, return raw volume and mark adjusted volume unavailable.
4. Do not treat price-factor adjustment as a complete corporate-action accounting model. Cash dividends, rights issues, bonus/capitalization, splits/reverse splits, and other share-count changes require an explicit corporate-action ledger and position/cash-flow treatment.
5. Do not silently fill missing factors, carry values across an unsupported action boundary, mix providers, or choose between conflicting same-cutoff revisions. Return an explicit unavailable/ambiguous result.
6. A point-in-time calculation must apply both `source_asof <= cutoff` and `ingested_at <= cutoff` to every versioned input. The selected convention version must itself have been reviewed and effective at the calculation's declared time.

## Verification evidence required before status=verified

The fixture set must include, where applicable:

- at least one unaffected interval where adjusted and raw price relationships remain stable under the declared convention;
- cash dividend / ex-dividend examples;
- split or bonus-share examples;
- capitalization or other share-count-change examples supported by the source;
- observations on both sides of each event, including the declared basis date;
- independently calculated expected values from official provider examples or a separately reviewed reference;
- checks for positive factors, ratio direction, normalization, OHLC ordering, price continuity, and deterministic repeatability;
- explicit negative cases for missing factors, conflicting revisions, unsupported action types, and out-of-effective-range dates.

A fixture must record source URLs/document identifiers, instrument, event date, relevant trade dates, raw values, source factors, expected multipliers, expected adjusted values, tolerances, and reviewer. Synthetic tests are useful for software behavior but cannot replace provider-specific evidence.

Verification is provider- and convention-version-specific. Evidence for one provider, product, market, or convention version does not authorize another.

## Integration sequence

1. Add and review the convention record/registry contract without enabling any provider arithmetic.
2. Obtain official provider documentation and representative event examples; record licensing and attribution constraints separately.
3. Build provider-specific fixtures and have the formula independently reviewed.
4. Mark only that exact convention version `verified`.
5. Implement the adjustment engine behind an explicit convention selection; preserve raw values and emit lineage metadata.
6. Add corporate-action ledger and position/return accounting as a separate backtest capability before claiming dividend-aware or corporate-action-aware performance.

Until steps 1–4 are complete for a named provider, Agu supports factor import and point-in-time history reads only. It does not claim forward-adjusted, backward-adjusted, or corporate-action-aware OHLCV/returns.


## Durable registry (schema v16)

The in-memory eligibility contract is now backed by the append-only DuckDB table
`adjustment_convention_versions`. Each revision records provider/convention IDs,
version, factor semantics, ratio direction, normalization, basis/effective dates,
evidence references, fixture-set identifier, review status, reviewer, review
timestamp, payload hash, and local creation timestamp.

`record_adjustment_convention` inserts a new immutable revision; an exact
repeat is idempotent, while a changed payload is retained as a separate revision.
No update/delete API is provided. Same-version conflicting verified revisions
remain visible and resolution fails closed rather than choosing one.

Registry resolution applies both local-ingestion time (`created_at`) and review
time (`reviewed_at`) cutoffs before checking provider, convention, status, and
trade-date effectiveness. This remains a metadata/evidence gate, not a factor
formula or adjusted-OHLCV implementation. No provider is pre-registered as
verified.
