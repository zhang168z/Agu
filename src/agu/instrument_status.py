"""Canonical normalization for historical instrument-master status labels."""

from __future__ import annotations

_DELISTED_STATUSES = frozenset({"delisted", "退市", "已退市"})
_INACTIVE_STATUSES = frozenset(
    {
        "inactive",
        "terminated",
        "terminated_listing",
        "terminated listing",
        "terminated-listing",
        "终止上市",
        "已终止上市",
    }
)


def classify_instrument_status(status: str | None) -> str | None:
    """Return the exclusion category for a known inactive status, else None."""
    normalized = "" if status is None else str(status).strip().casefold()
    if normalized in _DELISTED_STATUSES:
        return "delisted"
    if normalized in _INACTIVE_STATUSES:
        return "inactive"
    return None
