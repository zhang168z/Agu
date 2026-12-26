from datetime import UTC, date, datetime, timedelta

import pytest

from agu.adjustment_convention_registry import (
    list_adjustment_convention_versions,
    record_adjustment_convention,
    resolve_adjustment_convention_from_registry,
)
from agu.adjustment_conventions import AdjustmentConvention
from agu.config import Settings
from agu.storage import initialize_database


def _settings(tmp_path):
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def _convention(**overrides):
    values = {
        "provider_id": "provider-a",
        "convention_id": "price-factor-v1",
        "version": 1,
        "factor_semantic_type": "price_adjustment_ratio",
        "direction": "provider-documented numerator divided by denominator",
        "normalization_method": "provider-documented anchor",
        "basis_date": date(2026, 12, 18),
        "effective_from": date(2020, 1, 1),
        "effective_to": None,
        "evidence_url": "https://example.com/official-factor-doc",
        "evidence_reference": "Adjustment factors, section 4",
        "validation_fixture_set": "provider-a-factor-fixtures-v1",
    }
    values.update(overrides)
    return AdjustmentConvention(**values)


def test_registry_is_append_only_idempotent_and_provider_scoped(tmp_path):
    connection = initialize_database(_settings(tmp_path))
    try:
        first = _convention()
        first_hash = record_adjustment_convention(connection, first)
        assert record_adjustment_convention(connection, first) == first_hash
        verified = _convention(
            status="verified",
            reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
            reviewer="reviewer-a",
        )
        record_adjustment_convention(connection, verified)
        revisions = list_adjustment_convention_versions(
            connection, provider_id="provider-a", convention_id="price-factor-v1"
        )
        assert len(revisions) == 2
        assert {item.status for item in revisions} == {"unverified", "verified"}
        future_asof = datetime.now(UTC) + timedelta(minutes=1)
        assert resolve_adjustment_convention_from_registry(
            connection,
            provider_id="provider-a",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 18),
            asof=future_asof,
        ) == verified
        with pytest.raises(LookupError):
            resolve_adjustment_convention_from_registry(
                connection,
                provider_id="provider-b",
                convention_id="price-factor-v1",
                trade_date=date(2026, 12, 18),
                asof=future_asof,
            )
    finally:
        connection.close()


def test_registry_asof_obeys_review_and_ingestion_cutoffs(tmp_path):
    connection = initialize_database(_settings(tmp_path))
    reviewed_at = datetime(2026, 12, 20, tzinfo=UTC)
    recorded_at = datetime(2026, 12, 21, tzinfo=UTC)
    try:
        convention = _convention(
            status="verified", reviewed_at=reviewed_at, reviewer="reviewer-a"
        )
        record_adjustment_convention(connection, convention, recorded_at=recorded_at)
        assert resolve_adjustment_convention_from_registry(
            connection,
            provider_id="provider-a",
            convention_id="price-factor-v1",
            trade_date=date(2026, 12, 18),
            asof=recorded_at,
        ) == convention
        with pytest.raises(LookupError):
            resolve_adjustment_convention_from_registry(
                connection,
                provider_id="provider-a",
                convention_id="price-factor-v1",
                trade_date=date(2026, 12, 18),
                asof=recorded_at - timedelta(seconds=1),
            )
        with pytest.raises(LookupError):
            resolve_adjustment_convention_from_registry(
                connection,
                provider_id="provider-a",
                convention_id="price-factor-v1",
                trade_date=date(2026, 12, 18),
                asof=reviewed_at - timedelta(seconds=1),
            )
        with pytest.raises(ValueError, match="timezone-aware"):
            resolve_adjustment_convention_from_registry(
                connection,
                provider_id="provider-a",
                convention_id="price-factor-v1",
                trade_date=date(2026, 12, 18),
                asof=datetime(2026, 12, 26),
            )
    finally:
        connection.close()


def test_registry_preserves_conflicting_same_version_revisions_and_fails_closed(tmp_path):
    connection = initialize_database(_settings(tmp_path))
    reviewed_at = datetime(2026, 12, 20, tzinfo=UTC)
    recorded_at = datetime(2026, 12, 21, tzinfo=UTC)
    try:
        one = _convention(
            status="verified", reviewed_at=reviewed_at, reviewer="reviewer-a"
        )
        two = _convention(
            status="verified",
            reviewed_at=reviewed_at + timedelta(minutes=1),
            reviewer="reviewer-b",
            normalization_method="different reviewed anchor",
        )
        record_adjustment_convention(connection, one, recorded_at=recorded_at)
        record_adjustment_convention(connection, two, recorded_at=recorded_at)
        with pytest.raises(LookupError, match="ambiguous"):
            resolve_adjustment_convention_from_registry(
                connection,
                provider_id="provider-a",
                convention_id="price-factor-v1",
                trade_date=date(2026, 12, 18),
                asof=recorded_at,
            )
    finally:
        connection.close()
