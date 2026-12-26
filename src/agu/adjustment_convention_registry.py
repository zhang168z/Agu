"""Append-only DuckDB persistence for provider adjustment conventions."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from typing import Any

import duckdb

from agu.adjustment_conventions import (
    AdjustmentConvention,
    resolve_verified_adjustment_convention,
)


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime values must be timezone-aware")
    return value.astimezone(UTC).replace(tzinfo=None)


def _utc_aware(value: datetime | None) -> datetime | None:
    return None if value is None else value.replace(tzinfo=UTC)


def _payload(convention: AdjustmentConvention) -> dict[str, Any]:
    return {
        "provider_id": convention.provider_id,
        "convention_id": convention.convention_id,
        "version": convention.version,
        "factor_semantic_type": convention.factor_semantic_type,
        "direction": convention.direction,
        "normalization_method": convention.normalization_method,
        "basis_date": convention.basis_date.isoformat(),
        "effective_from": convention.effective_from.isoformat(),
        "effective_to": (
            None if convention.effective_to is None
            else convention.effective_to.isoformat()
        ),
        "evidence_url": convention.evidence_url,
        "evidence_reference": convention.evidence_reference,
        "validation_fixture_set": convention.validation_fixture_set,
        "status": convention.status,
        "reviewed_at": (
            None if convention.reviewed_at is None
            else convention.reviewed_at.astimezone(UTC).isoformat()
        ),
        "reviewer": convention.reviewer,
    }


def record_adjustment_convention(
    connection: duckdb.DuckDBPyConnection,
    convention: AdjustmentConvention,
    *,
    recorded_at: datetime | None = None,
) -> str:
    """Append one immutable convention revision and return its payload hash.

    Repeating the exact payload is idempotent. A changed payload is a new
    revision row; it never updates or deletes an earlier review decision.
    """
    payload = _payload(convention)
    payload_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    params = [
        convention.provider_id,
        convention.convention_id,
        convention.version,
        convention.factor_semantic_type,
        convention.direction,
        convention.normalization_method,
        convention.basis_date,
        convention.effective_from,
        convention.effective_to,
        convention.evidence_url,
        convention.evidence_reference,
        convention.validation_fixture_set,
        convention.status,
        (
            None if convention.reviewed_at is None
            else _utc_naive(convention.reviewed_at)
        ),
        convention.reviewer,
        payload_hash,
    ]
    if recorded_at is None:
        connection.execute(
            """
            INSERT INTO adjustment_convention_versions (
                provider_id, convention_id, version, factor_semantic_type,
                direction, normalization_method, basis_date, effective_from,
                effective_to, evidence_url, evidence_reference,
                validation_fixture_set, status, reviewed_at, reviewer, payload_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            params,
        )
    else:
        connection.execute(
            """
            INSERT INTO adjustment_convention_versions (
                provider_id, convention_id, version, factor_semantic_type,
                direction, normalization_method, basis_date, effective_from,
                effective_to, evidence_url, evidence_reference,
                validation_fixture_set, status, reviewed_at, reviewer,
                payload_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            [*params, _utc_naive(recorded_at)],
        )
    return payload_hash


def list_adjustment_convention_versions(
    connection: duckdb.DuckDBPyConnection,
    *,
    provider_id: str,
    convention_id: str,
) -> tuple[AdjustmentConvention, ...]:
    """Return all recorded revisions for one provider/convention pair."""
    provider_id = provider_id.strip()
    convention_id = convention_id.strip()
    if not provider_id or not convention_id:
        raise ValueError("provider_id and convention_id cannot be empty")
    rows = connection.execute(
        """
        SELECT provider_id, convention_id, version, factor_semantic_type,
               direction, normalization_method, basis_date, effective_from,
               effective_to, evidence_url, evidence_reference,
               validation_fixture_set, status, reviewed_at, reviewer
        FROM adjustment_convention_versions
        WHERE provider_id = ? AND convention_id = ?
        ORDER BY version, reviewed_at, payload_hash
        """,
        [provider_id, convention_id],
    ).fetchall()
    return tuple(
        AdjustmentConvention(
            provider_id=row[0],
            convention_id=row[1],
            version=row[2],
            factor_semantic_type=row[3],
            direction=row[4],
            normalization_method=row[5],
            basis_date=row[6],
            effective_from=row[7],
            effective_to=row[8],
            evidence_url=row[9],
            evidence_reference=row[10],
            validation_fixture_set=row[11],
            status=row[12],
            reviewed_at=_utc_aware(row[13]),
            reviewer=row[14],
        )
        for row in rows
    )


def resolve_adjustment_convention_from_registry(
    connection: duckdb.DuckDBPyConnection,
    *,
    provider_id: str,
    convention_id: str,
    trade_date: date,
    asof: datetime,
) -> AdjustmentConvention:
    """Resolve only revisions both recorded and reviewed by the requested asof."""
    asof_utc = _utc_naive(asof)
    revisions = list_adjustment_convention_versions(
        connection,
        provider_id=provider_id,
        convention_id=convention_id,
    )
    visible = tuple(
        item for item in revisions
        if item.reviewed_at is not None and item.reviewed_at <= asof
    )
    # The table's created_at is the local-ingestion cutoff. Filter it in SQL
    # before resolving so later corrections cannot leak into earlier queries.
    visible_hashes = {
        row[0]
        for row in connection.execute(
            """
            SELECT payload_hash FROM adjustment_convention_versions
            WHERE provider_id = ? AND convention_id = ? AND created_at <= ?
            """,
            [provider_id.strip(), convention_id.strip(), asof_utc],
        ).fetchall()
    }
    visible = tuple(
        item for item in visible
        if hashlib.sha256(
            json.dumps(_payload(item), sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest() in visible_hashes
    )
    return resolve_verified_adjustment_convention(
        visible,
        provider_id=provider_id,
        convention_id=convention_id,
        trade_date=trade_date,
        asof=asof,
    )
