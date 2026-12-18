"""Append-only strategy version governance with an explicit manual promotion gate."""

from __future__ import annotations  # noqa: I001

import dataclasses
import datetime as dt
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation


_STRATEGY_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CODE_HASH = re.compile(r"^[0-9a-f]{64}$")
_VALID_STATUSES = {"experimental", "validated", "formal", "rejected", "retired"}


@dataclasses.dataclass(frozen=True, slots=True)
class StrategyVersionState:
    strategy_id: str
    version: int
    strategy_name: str
    hypothesis: str
    config: dict[str, object]
    code_hash: str
    parent_version: int | None
    created_by: str
    created_at: dt.datetime
    status: str
    latest_event_at: dt.datetime
    latest_event_type: str


@dataclasses.dataclass(frozen=True, slots=True)
class StrategyVersionEvent:
    event_id: str
    strategy_id: str
    version: int
    event_type: str
    from_status: str | None
    to_status: str
    actor: str
    event_at: dt.datetime
    details: dict[str, object]


def _canonical_json(value: dict[str, object]) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("configuration and evidence must be finite JSON values") from exc


def _event_id(
    strategy_id: str,
    version: int,
    event_type: str,
    actor: str,
    event_at: dt.datetime,
    details_json: str,
) -> str:
    material = "|".join(
        (
            strategy_id,
            str(version),
            event_type,
            actor,
            event_at.isoformat(),
            details_json,
        )
    )
    return hashlib.sha256(material.encode()).hexdigest()


def _append_event(
    connection,
    *,
    strategy_id: str,
    version: int,
    event_type: str,
    from_status: str | None,
    to_status: str,
    actor: str,
    details: dict[str, object],
) -> StrategyVersionEvent:
    event_at = dt.datetime.now(dt.UTC)
    details_json = _canonical_json(details)
    event_id = _event_id(
        strategy_id,
        version,
        event_type,
        actor,
        event_at,
        details_json,
    )
    connection.execute(
        """
        INSERT INTO strategy_version_events (
            event_id, strategy_id, version, event_type, from_status,
            to_status, actor, event_at, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            event_id,
            strategy_id,
            version,
            event_type,
            from_status,
            to_status,
            actor,
            event_at.replace(tzinfo=None),
            details_json,
        ],
    )
    return StrategyVersionEvent(
        event_id=event_id,
        strategy_id=strategy_id,
        version=version,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        actor=actor,
        event_at=event_at,
        details=details,
    )


def _latest_event(connection, strategy_id: str, version: int):
    return connection.execute(
        """
        SELECT event_type, to_status, actor, event_at, details_json
        FROM strategy_version_events
        WHERE strategy_id = ? AND version = ?
        ORDER BY event_at DESC, event_id DESC
        LIMIT 1
        """,
        [strategy_id, version],
    ).fetchone()


def _load_version(connection, strategy_id: str, version: int) -> StrategyVersionState:
    row = connection.execute(
        """
        SELECT strategy_name, hypothesis, config_json, code_hash, parent_version,
               created_by, created_at
        FROM strategy_versions
        WHERE strategy_id = ? AND version = ?
        """,
        [strategy_id, version],
    ).fetchone()
    if row is None:
        raise ValueError("strategy version does not exist")
    latest = _latest_event(connection, strategy_id, version)
    if latest is None:
        raise RuntimeError("strategy version has no lifecycle event")
    return StrategyVersionState(
        strategy_id=strategy_id,
        version=version,
        strategy_name=row[0],
        hypothesis=row[1],
        config=json.loads(row[2]),
        code_hash=row[3],
        parent_version=row[4],
        created_by=row[5],
        created_at=row[6].replace(tzinfo=dt.UTC),
        status=latest[1],
        latest_event_at=latest[3].replace(tzinfo=dt.UTC),
        latest_event_type=latest[0],
    )


def create_strategy_version(
    connection,
    *,
    strategy_id: str,
    strategy_name: str,
    hypothesis: str,
    config: dict[str, object],
    code_hash: str,
    created_by: str,
    parent_version: int | None = None,
) -> StrategyVersionState:
    strategy_id = strategy_id.strip()
    strategy_name = strategy_name.strip()
    hypothesis = hypothesis.strip()
    created_by = created_by.strip()
    if not _STRATEGY_ID.fullmatch(strategy_id):
        raise ValueError("strategy_id must be a lowercase slug of at most 64 characters")
    if not strategy_name or len(strategy_name) > 120:
        raise ValueError("strategy_name must contain 1 to 120 characters")
    if not hypothesis or len(hypothesis) > 2_000:
        raise ValueError("hypothesis must contain 1 to 2000 characters")
    if not created_by or len(created_by) > 120:
        raise ValueError("created_by must contain 1 to 120 characters")
    if not isinstance(config, dict) or len(config) > 200:
        raise ValueError("config must be a JSON object with at most 200 keys")
    if not _CODE_HASH.fullmatch(code_hash):
        raise ValueError("code_hash must be a lowercase SHA-256 hex digest")
    config_json = _canonical_json(config)

    connection.execute("BEGIN TRANSACTION")
    try:
        if parent_version is not None:
            parent = connection.execute(
                """
                SELECT 1 FROM strategy_versions
                WHERE strategy_id = ? AND version = ?
                """,
                [strategy_id, parent_version],
            ).fetchone()
            if parent is None:
                raise ValueError("parent_version does not exist for this strategy")
        version = connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM strategy_versions WHERE strategy_id = ?",
            [strategy_id],
        ).fetchone()[0]
        connection.execute(
            """
            INSERT INTO strategy_versions (
                strategy_id, version, strategy_name, hypothesis, config_json,
                code_hash, parent_version, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                strategy_id,
                version,
                strategy_name,
                hypothesis,
                config_json,
                code_hash,
                parent_version,
                created_by,
            ],
        )
        _append_event(
            connection,
            strategy_id=strategy_id,
            version=version,
            event_type="created",
            from_status=None,
            to_status="experimental",
            actor=created_by,
            details={"note": "new immutable strategy version"},
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return _load_version(connection, strategy_id, version)


def record_strategy_validation(
    connection,
    *,
    strategy_id: str,
    version: int,
    actor: str,
    evidence: dict[str, object],
) -> StrategyVersionState:
    actor = actor.strip()
    if not actor:
        raise ValueError("actor is required")
    required = {
        "out_of_sample_trade_count",
        "walk_forward_folds",
        "walk_forward_positive_folds",
        "data_quality_coverage_pct",
        "lookahead_checks_passed",
        "survivorship_bias_controls_passed",
        "cost_model_included",
        "price_limit_model_included",
        "validation_summary",
    }
    missing = required.difference(evidence)
    if missing:
        raise ValueError(f"validation evidence is missing: {', '.join(sorted(missing))}")
    if (
        not isinstance(evidence["validation_summary"], str)
        or not evidence["validation_summary"].strip()
    ):
        raise ValueError("validation_summary is required")
    for field in (
        "lookahead_checks_passed",
        "survivorship_bias_controls_passed",
        "cost_model_included",
        "price_limit_model_included",
    ):
        if not isinstance(evidence[field], bool):
            raise ValueError(f"{field} must be boolean")

    count_fields = (
        "out_of_sample_trade_count",
        "walk_forward_folds",
        "walk_forward_positive_folds",
    )
    for field in count_fields:
        if isinstance(evidence[field], bool) or not isinstance(evidence[field], int):
            raise ValueError(f"{field} must be an integer")
    try:
        trades = evidence["out_of_sample_trade_count"]
        folds = evidence["walk_forward_folds"]
        positive_folds = evidence["walk_forward_positive_folds"]
        coverage = Decimal(str(evidence["data_quality_coverage_pct"]))
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError("validation counts and coverage must be numeric") from exc
    if trades < 0 or folds < 0 or positive_folds < 0:
        raise ValueError("validation counts cannot be negative")
    if positive_folds > folds:
        raise ValueError("walk_forward_positive_folds cannot exceed total folds")
    if not coverage.is_finite() or not 0 <= coverage <= 100:
        raise ValueError("data_quality_coverage_pct must be between 0 and 100")

    failed: list[str] = []
    if trades < 30:
        failed.append("out_of_sample_trade_count_below_30")
    if folds < 3:
        failed.append("walk_forward_folds_below_3")
    if positive_folds < (folds + 1) // 2:
        failed.append("fewer_than_half_walk_forward_folds_positive")
    if coverage < Decimal("95"):
        failed.append("data_quality_coverage_below_95_pct")
    for field in (
        "lookahead_checks_passed",
        "survivorship_bias_controls_passed",
        "cost_model_included",
        "price_limit_model_included",
    ):
        if evidence[field] is not True:
            failed.append(f"{field}_not_passed")

    connection.execute("BEGIN TRANSACTION")
    try:
        current = _load_version(connection, strategy_id, version)
        if current.status != "experimental":
            raise ValueError("only experimental versions can be validated")
        details = {
            **evidence,
            "passed": not failed,
            "failed_criteria": failed,
        }
        _append_event(
            connection,
            strategy_id=strategy_id,
            version=version,
            event_type="validation_passed" if not failed else "validation_failed",
            from_status="experimental",
            to_status="validated" if not failed else "experimental",
            actor=actor,
            details=details,
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return _load_version(connection, strategy_id, version)


def approve_strategy_version(
    connection,
    *,
    strategy_id: str,
    version: int,
    approved_by: str,
    approval_note: str,
) -> StrategyVersionState:
    approved_by = approved_by.strip()
    approval_note = approval_note.strip()
    if not approved_by:
        raise ValueError("approved_by is required for manual promotion")
    if not approval_note:
        raise ValueError("approval_note is required for manual promotion")
    connection.execute("BEGIN TRANSACTION")
    try:
        current = _load_version(connection, strategy_id, version)
        if current.status != "validated":
            raise ValueError("only validated versions can be manually promoted")
        formal_versions = connection.execute(
            """
            WITH latest AS (
                SELECT strategy_id, version, to_status,
                       ROW_NUMBER() OVER (
                           PARTITION BY strategy_id, version
                           ORDER BY event_at DESC, event_id DESC
                       ) AS event_rank
                FROM strategy_version_events
                WHERE strategy_id = ?
            )
            SELECT version FROM latest
            WHERE event_rank = 1 AND to_status = 'formal' AND version <> ?
            """,
            [strategy_id, version],
        ).fetchall()
        for (previous_version,) in formal_versions:
            _append_event(
                connection,
                strategy_id=strategy_id,
                version=int(previous_version),
                event_type="retired",
                from_status="formal",
                to_status="retired",
                actor=approved_by,
                details={
                    "reason": "replaced_by_new_formal_version",
                    "replacement_version": version,
                    "approval_note": approval_note,
                },
            )
        _append_event(
            connection,
            strategy_id=strategy_id,
            version=version,
            event_type="approved",
            from_status="validated",
            to_status="formal",
            actor=approved_by,
            details={"approval_note": approval_note, "manual_approval": True},
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return _load_version(connection, strategy_id, version)


def reject_strategy_version(
    connection,
    *,
    strategy_id: str,
    version: int,
    rejected_by: str,
    reason: str,
) -> StrategyVersionState:
    rejected_by = rejected_by.strip()
    reason = reason.strip()
    if not rejected_by or not reason:
        raise ValueError("rejected_by and reason are required")
    connection.execute("BEGIN TRANSACTION")
    try:
        current = _load_version(connection, strategy_id, version)
        if current.status not in {"experimental", "validated"}:
            raise ValueError("only experimental or validated versions can be rejected")
        _append_event(
            connection,
            strategy_id=strategy_id,
            version=version,
            event_type="rejected",
            from_status=current.status,
            to_status="rejected",
            actor=rejected_by,
            details={"reason": reason},
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return _load_version(connection, strategy_id, version)


def list_strategy_versions(
    connection,
    *,
    strategy_id: str | None = None,
    status: str | None = None,
    limit: int = 200,
) -> tuple[StrategyVersionState, ...]:
    if status is not None and status not in _VALID_STATUSES:
        raise ValueError("invalid strategy status")
    if not 1 <= limit <= 1_000:
        raise ValueError("limit must be between 1 and 1000")
    filters: list[str] = []
    params: list[object] = []
    if strategy_id is not None:
        if not _STRATEGY_ID.fullmatch(strategy_id):
            raise ValueError("invalid strategy_id")
        filters.append("v.strategy_id = ?")
        params.append(strategy_id)
    if status is not None:
        filters.append("latest.to_status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    rows = connection.execute(
        f"""
        WITH latest AS (
            SELECT strategy_id, version, event_type, to_status, event_at,
                   ROW_NUMBER() OVER (
                       PARTITION BY strategy_id, version
                       ORDER BY event_at DESC, event_id DESC
                   ) AS event_rank
            FROM strategy_version_events
        )
        SELECT v.strategy_id, v.version
        FROM strategy_versions v
        JOIN latest
          ON latest.strategy_id = v.strategy_id
         AND latest.version = v.version
         AND latest.event_rank = 1
        {where}
        ORDER BY v.strategy_id, v.version DESC
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return tuple(
        _load_version(connection, row[0], int(row[1]))
        for row in rows
    )


def list_strategy_events(
    connection,
    *,
    strategy_id: str,
    version: int,
) -> tuple[StrategyVersionEvent, ...]:
    rows = connection.execute(
        """
        SELECT event_id, strategy_id, version, event_type, from_status,
               to_status, actor, event_at, details_json
        FROM strategy_version_events
        WHERE strategy_id = ? AND version = ?
        ORDER BY event_at, event_id
        """,
        [strategy_id, version],
    ).fetchall()
    return tuple(
        StrategyVersionEvent(
            event_id=row[0],
            strategy_id=row[1],
            version=int(row[2]),
            event_type=row[3],
            from_status=row[4],
            to_status=row[5],
            actor=row[6],
            event_at=row[7].replace(tzinfo=dt.UTC),
            details=json.loads(row[8]),
        )
        for row in rows
    )
