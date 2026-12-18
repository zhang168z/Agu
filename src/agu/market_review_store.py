"""Append-only persistence for immutable, component-timestamped market reviews."""

from __future__ import annotations  # noqa: I001

import dataclasses
import datetime as dt
import hashlib
import json


COMPONENTS = (
    "index",
    "breadth",
    "activity",
    "turnover_expansion",
    "limits",
    "ladder",
    "regime",
)


@dataclasses.dataclass(frozen=True, slots=True)
class MarketReviewSnapshot:
    snapshot_id: str
    trade_date: dt.date
    asof: dt.datetime
    index_id: str
    payload_hash: str
    source_timestamps: dict[str, str | None]
    report: dict[str, object]
    created_at: dt.datetime


@dataclasses.dataclass(frozen=True, slots=True)
class MarketReviewPersistResult:
    snapshot: MarketReviewSnapshot
    created: bool


def _normalize_report(report: dict[str, object]) -> tuple[object, ...]:
    if not isinstance(report, dict):
        raise ValueError("report must be a JSON object")
    required = {"trade_date", "asof", "index", "breadth", "activity",
                "turnover_expansion", "limits", "ladder", "regime", "warnings"}
    missing = required.difference(report)
    if missing:
        raise ValueError(f"market review is missing fields: {', '.join(sorted(missing))}")
    trade_date = dt.date.fromisoformat(report["trade_date"])
    asof_value = report["asof"]
    asof = (
        dt.datetime.fromisoformat(asof_value)
        if isinstance(asof_value, str)
        else asof_value
    )
    if not isinstance(asof, dt.datetime) or asof.tzinfo is None:
        raise ValueError("report asof must include a timezone offset")
    asof = asof.astimezone(dt.UTC)
    index_payload = report["index"]
    if not isinstance(index_payload, dict) or not index_payload.get("index_id"):
        raise ValueError("market review must include index.index_id")
    index_id = str(index_payload["index_id"]).strip()
    if not index_id or len(index_id) > 32:
        raise ValueError("index.index_id must contain 1 to 32 characters")
    source_timestamps: dict[str, str | None] = {}
    for component in COMPONENTS:
        payload = report[component]
        if not isinstance(payload, dict):
            raise ValueError(f"market review component {component} must be an object")
        timestamp = payload.get("asof")
        if timestamp is not None:
            parsed = (
                dt.datetime.fromisoformat(timestamp)
                if isinstance(timestamp, str)
                else timestamp
            )
            if not isinstance(parsed, dt.datetime) or parsed.tzinfo is None:
                raise ValueError(f"component {component} asof must include a timezone offset")
            parsed = parsed.astimezone(dt.UTC)
            if parsed > asof:
                raise ValueError(
                    f"component {component} timestamp cannot be later than report asof"
                )
            source_timestamps[component] = parsed.isoformat()
        else:
            source_timestamps[component] = None
    report_json = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    timestamps_json = json.dumps(
        source_timestamps,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    payload_hash = hashlib.sha256(report_json.encode()).hexdigest()
    snapshot_id = hashlib.sha256(
        f"{trade_date.isoformat()}|{asof.isoformat()}|{index_id}|{payload_hash}".encode()
    ).hexdigest()
    return (
        snapshot_id,
        trade_date,
        asof.replace(tzinfo=None),
        index_id,
        report_json,
        timestamps_json,
        payload_hash,
        10,
    )


def persist_market_review_snapshot(
    connection,
    report: dict[str, object],
) -> MarketReviewPersistResult:
    """Persist one immutable review payload; identical retries are idempotent."""
    normalized = _normalize_report(report)
    snapshot_id = normalized[0]
    connection.execute("BEGIN TRANSACTION")
    try:
        existing = connection.execute(
            "SELECT 1 FROM market_review_versions WHERE snapshot_id = ?",
            [snapshot_id],
        ).fetchone()
        if existing:
            connection.execute("COMMIT")
            created = False
        else:
            connection.execute(
                """
                INSERT INTO market_review_versions (
                    snapshot_id, trade_date, review_asof, index_id, report_json,
                    source_timestamps_json, payload_hash, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                list(normalized),
            )
            connection.execute("COMMIT")
            created = True
    except Exception:
        connection.execute("ROLLBACK")
        raise
    snapshot = get_market_review_snapshot(connection, snapshot_id)
    if snapshot is None:
        raise RuntimeError("persisted market review snapshot could not be reloaded")
    return MarketReviewPersistResult(snapshot=snapshot, created=created)


def get_market_review_snapshot(
    connection,
    snapshot_id: str,
) -> MarketReviewSnapshot | None:
    row = connection.execute(
        """
        SELECT snapshot_id, trade_date, review_asof, index_id, payload_hash,
               source_timestamps_json, report_json, created_at
        FROM market_review_versions
        WHERE snapshot_id = ?
        """,
        [snapshot_id],
    ).fetchone()
    if row is None:
        return None
    return MarketReviewSnapshot(
        snapshot_id=row[0],
        trade_date=row[1],
        asof=row[2].replace(tzinfo=dt.UTC),
        index_id=row[3],
        payload_hash=row[4],
        source_timestamps=json.loads(row[5]),
        report=json.loads(row[6]),
        created_at=row[7].replace(tzinfo=dt.UTC),
    )


def list_market_review_snapshots(
    connection,
    *,
    start_date: dt.date | None = None,
    end_date: dt.date | None = None,
    index_id: str | None = None,
    limit: int = 100,
) -> tuple[MarketReviewSnapshot, ...]:
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    filters: list[str] = []
    params: list[object] = []
    if start_date is not None:
        filters.append("trade_date >= ?")
        params.append(start_date)
    if end_date is not None:
        filters.append("trade_date <= ?")
        params.append(end_date)
    if index_id is not None:
        if not index_id.strip():
            raise ValueError("index_id cannot be empty")
        filters.append("index_id = ?")
        params.append(index_id.strip())
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    rows = connection.execute(
        f"""
        SELECT snapshot_id FROM market_review_versions
        {where}
        ORDER BY trade_date DESC, review_asof DESC, created_at DESC
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    snapshots = [
        get_market_review_snapshot(connection, row[0])
        for row in rows
    ]
    return tuple(item for item in snapshots if item is not None)
