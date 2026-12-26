"""Provider-scoped adjustment convention contracts and verification gate.

This module does not implement a price-adjustment formula. It prevents opaque
provider factors from being used until a precise convention is reviewed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True, slots=True)
class AdjustmentConvention:
    """Immutable description of one provider's factor semantics."""

    provider_id: str
    convention_id: str
    version: int
    factor_semantic_type: str
    direction: str
    normalization_method: str
    basis_date: date
    effective_from: date
    effective_to: date | None
    evidence_url: str
    evidence_reference: str
    validation_fixture_set: str
    status: str = "unverified"
    reviewed_at: datetime | None = None
    reviewer: str | None = None

    def __post_init__(self) -> None:
        required = (
            self.provider_id,
            self.convention_id,
            self.factor_semantic_type,
            self.direction,
            self.normalization_method,
            self.evidence_url,
            self.evidence_reference,
            self.validation_fixture_set,
        )
        if any(not value.strip() for value in required):
            raise ValueError("adjustment convention fields cannot be empty")
        if self.version < 1:
            raise ValueError("convention version must be positive")
        if self.status not in {"unverified", "verified", "rejected"}:
            raise ValueError("status must be unverified, verified, or rejected")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to cannot precede effective_from")
        if not self.evidence_url.startswith("https://"):
            raise ValueError("evidence_url must use HTTPS")
        if self.status == "verified":
            if self.reviewed_at is None or self.reviewed_at.tzinfo is None:
                raise ValueError("verified conventions require timezone-aware reviewed_at")
            if not self.reviewer or not self.reviewer.strip():
                raise ValueError("verified conventions require a reviewer")
        elif self.reviewed_at is not None and self.reviewed_at.tzinfo is None:
            raise ValueError("reviewed_at must be timezone-aware")


def resolve_verified_adjustment_convention(
    conventions: tuple[AdjustmentConvention, ...],
    *,
    provider_id: str,
    convention_id: str,
    trade_date: date,
    asof: datetime,
) -> AdjustmentConvention:
    """Resolve exactly one verified, reviewed convention visible at asof.

    This is an eligibility gate only; callers still need a provider-specific
    formula implementation and independently validated fixtures.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    provider_id = provider_id.strip()
    convention_id = convention_id.strip()
    if not provider_id or not convention_id:
        raise ValueError("provider_id and convention_id cannot be empty")

    candidates = tuple(
        item
        for item in conventions
        if item.provider_id == provider_id
        and item.convention_id == convention_id
        and item.status == "verified"
        and item.reviewed_at is not None
        and item.reviewed_at <= asof
        and item.effective_from <= trade_date
        and (item.effective_to is None or trade_date <= item.effective_to)
    )
    if not candidates:
        raise LookupError("no verified adjustment convention is visible for this request")
    latest_version = max(item.version for item in candidates)
    latest = tuple(item for item in candidates if item.version == latest_version)
    if len(latest) != 1:
        raise LookupError("ambiguous verified adjustment convention versions")
    return latest[0]
