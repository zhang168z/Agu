from datetime import UTC, date, datetime, timedelta

import pytest

from agu.adjustment_conventions import (
    AdjustmentConvention,
    resolve_verified_adjustment_convention,
)


def _convention(**overrides):
    values = {
        "provider_id": "provider-a",
        "convention_id": "price-factor-v1",
        "version": 1,
        "factor_semantic_type": "price_adjustment_ratio",
        "direction": "explicit-provider-defined-ratio",
        "normalization_method": "provider-documented-anchor",
        "basis_date": date(2026, 12, 18),
        "effective_from": date(2020, 1, 1),
        "effective_to": None,
        "evidence_url": "https://example.com/official-factor-doc",
        "evidence_reference": "Adjustment factors, section 4",
        "validation_fixture_set": "provider-a-factor-fixtures-v1",
    }
    values.update(overrides)
    return AdjustmentConvention(**values)


def test_new_convention_defaults_to_unverified_and_is_immutable():
    convention = _convention()
    assert convention.status == "unverified"
    with pytest.raises((AttributeError, TypeError)):
        convention.status = "verified"


def test_unverified_convention_cannot_be_resolved():
    with pytest.raises(LookupError, match="no verified"):
        resolve_verified_adjustment_convention(
            (_convention(),),
            provider_id="provider-a",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 18),
            asof=datetime.now(UTC),
        )


def test_verified_convention_requires_review_evidence():
    with pytest.raises(ValueError, match="reviewed_at"):
        _convention(status="verified")


def test_resolver_requires_provider_and_convention_match():
    verified = _convention(
        status="verified",
        reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
        reviewer="independent-review",
    )
    with pytest.raises(LookupError):
        resolve_verified_adjustment_convention(
            (verified,),
            provider_id="provider-b",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 18),
            asof=datetime(2026, 12, 26, tzinfo=UTC),
        )


def test_resolver_honors_review_time_and_effective_dates():
    verified = _convention(
        status="verified",
        reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
        reviewer="independent-review",
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 20),
    )
    with pytest.raises(LookupError):
        resolve_verified_adjustment_convention(
            (verified,),
            provider_id="provider-a",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 18),
            asof=datetime(2026, 12, 19, tzinfo=UTC),
        )
    with pytest.raises(LookupError):
        resolve_verified_adjustment_convention(
            (verified,),
            provider_id="provider-a",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 21),
            asof=datetime(2026, 12, 26, tzinfo=UTC),
        )
    assert resolve_verified_adjustment_convention(
        (verified,),
        provider_id="provider-a",
        convention_id="price-factor-v1",
        trade_date=date(2026, 12, 18),
        asof=datetime(2026, 12, 26, tzinfo=UTC),
    ) is verified


def test_resolver_rejects_ambiguous_same_version():
    reviewed = datetime(2026, 12, 20, tzinfo=UTC)
    first = _convention(
        status="verified", reviewed_at=reviewed, reviewer="reviewer-a"
    )
    second = _convention(
        status="verified",
        reviewed_at=reviewed + timedelta(minutes=1),
        reviewer="reviewer-b",
    )
    with pytest.raises(LookupError, match="ambiguous"):
        resolve_verified_adjustment_convention(
            (first, second),
            provider_id="provider-a",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 18),
            asof=datetime(2026, 12, 26, tzinfo=UTC),
        )


def test_convention_rejects_invalid_status_and_non_https_evidence():
    with pytest.raises(ValueError, match="status"):
        _convention(status="approved")
    with pytest.raises(ValueError, match="HTTPS"):
        _convention(evidence_url="http://example.com/doc")
