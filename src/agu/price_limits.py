"""Point-in-time A-share price-limit rules and daily-bar observations."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path

import duckdb


class LimitState(StrEnum):
    NO_LIMIT = "no_limit"
    LIMIT_UP = "limit_up"
    ONE_WORD_LIMIT_UP = "one_word_limit_up"
    TOUCHED_UP_UNSEALED = "touched_up_unsealed"
    LIMIT_DOWN = "limit_down"
    ONE_WORD_LIMIT_DOWN = "one_word_limit_down"
    TOUCHED_DOWN_UNSEALED = "touched_down_unsealed"
    NORMAL = "normal"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class PriceLimitRule:
    exchange: str
    board: str
    security_status: str
    effective_from: date
    effective_to: date | None
    limit_pct: Decimal | None
    no_limit_first_sessions: int
    tick_size: Decimal
    source: str
    source_asof: datetime

    def __post_init__(self) -> None:
        if not self.exchange.strip() or not self.board.strip() or not self.security_status.strip():
            raise ValueError("exchange, board and security_status are required")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must not precede effective_from")
        if self.limit_pct is not None and not (
            Decimal("0") < self.limit_pct < Decimal("1")
        ):
            raise ValueError("limit_pct must be between 0 and 1")
        if self.no_limit_first_sessions < 0 or self.tick_size <= 0:
            raise ValueError("invalid no-limit session count or tick size")
        if not self.source.strip() or self.source_asof.tzinfo is None:
            raise ValueError("source and timezone-aware source_asof are required")


@dataclass(frozen=True, slots=True)
class LimitObservation:
    state: LimitState
    upper_price: Decimal | None
    lower_price: Decimal | None
    close_return_pct: Decimal | None
    rule_source: str | None


def _round_to_tick(price: Decimal, tick: Decimal) -> Decimal:
    units = (price / tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return (units * tick).quantize(tick)


def select_rule(
    rules: list[PriceLimitRule],
    *,
    exchange: str,
    board: str,
    security_status: str,
    trade_date: date,
    asof: datetime,
) -> PriceLimitRule | None:
    """Select the latest rule available at decision time; ambiguous rules fail closed."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC)
    eligible = [
        rule
        for rule in rules
        if rule.exchange == exchange
        and rule.board == board
        and rule.security_status == security_status
        and rule.effective_from <= trade_date
        and (rule.effective_to is None or trade_date <= rule.effective_to)
        and rule.source_asof.astimezone(UTC) <= cutoff
    ]
    if not eligible:
        return None
    latest = max(rule.source_asof.astimezone(UTC) for rule in eligible)
    selected = [
        rule for rule in eligible if rule.source_asof.astimezone(UTC) == latest
    ]
    if len(selected) != 1:
        raise ValueError("ambiguous price-limit rules at requested asof")
    return selected[0]


def observe_daily_limit(
    rule: PriceLimitRule | None,
    *,
    trade_date: date,
    listing_session: int | None,
    previous_close: Decimal,
    open_price: Decimal,
    high: Decimal,
    low: Decimal,
    close: Decimal,
) -> LimitObservation:
    """Classify only facts provable from daily OHLC; missing inputs remain unknown."""
    prices = (previous_close, open_price, high, low, close)
    if (
        any(price <= 0 for price in prices)
        or high < max(open_price, close, low)
        or low > min(open_price, close, high)
    ):
        raise ValueError("invalid previous close or OHLC values")
    if rule is None or trade_date < rule.effective_from or (
        rule.effective_to is not None and trade_date > rule.effective_to
    ):
        return LimitObservation(LimitState.UNKNOWN, None, None, None, None)
    if rule.no_limit_first_sessions and listing_session is None:
        return LimitObservation(LimitState.UNKNOWN, None, None, None, rule.source)
    if listing_session is not None and listing_session < 1:
        raise ValueError("listing_session must be >= 1")
    if rule.no_limit_first_sessions and listing_session <= rule.no_limit_first_sessions:
        return LimitObservation(LimitState.NO_LIMIT, None, None, None, rule.source)
    if rule.limit_pct is None:
        return LimitObservation(LimitState.NO_LIMIT, None, None, None, rule.source)

    upper = _round_to_tick(
        previous_close * (Decimal("1") + rule.limit_pct), rule.tick_size
    )
    lower = _round_to_tick(
        previous_close * (Decimal("1") - rule.limit_pct), rule.tick_size
    )
    if close == upper:
        state = (
            LimitState.ONE_WORD_LIMIT_UP
            if open_price == high == low == close
            else LimitState.LIMIT_UP
        )
    elif high >= upper:
        state = LimitState.TOUCHED_UP_UNSEALED
    elif close == lower:
        state = (
            LimitState.ONE_WORD_LIMIT_DOWN
            if open_price == high == low == close
            else LimitState.LIMIT_DOWN
        )
    elif low <= lower:
        state = LimitState.TOUCHED_DOWN_UNSEALED
    else:
        state = LimitState.NORMAL
    close_return = (close / previous_close - Decimal("1")) * Decimal("100")
    return LimitObservation(state, upper, lower, close_return, rule.source)


@dataclass(frozen=True, slots=True)
class StreakObservation:
    trade_date: date
    state: LimitState


def calculate_limit_up_streaks(
    observations: list[StreakObservation],
) -> dict[date, int | None]:
    """Count consecutive sessions; unknown observations break certainty."""
    ordered = sorted(observations, key=lambda item: item.trade_date)
    if len({item.trade_date for item in ordered}) != len(ordered):
        raise ValueError("duplicate trade_date in streak observations")
    result: dict[date, int | None] = {}
    streak = 0
    known = True
    for item in ordered:
        if item.state == LimitState.UNKNOWN:
            known = False
            streak = 0
            result[item.trade_date] = None
        elif item.state in {LimitState.LIMIT_UP, LimitState.ONE_WORD_LIMIT_UP}:
            if known:
                streak += 1
                result[item.trade_date] = streak
            else:
                result[item.trade_date] = None
        else:
            known = True
            streak = 0
            result[item.trade_date] = 0
    return result


def persist_price_limit_rules(connection, rules: list[PriceLimitRule]) -> int:
    """Append immutable source-attributed rules; identical imports are idempotent."""
    if not rules:
        return 0
    rows = [
        (
            rule.exchange,
            rule.board,
            rule.security_status,
            rule.effective_from,
            rule.effective_to,
            rule.limit_pct,
            rule.no_limit_first_sessions,
            rule.tick_size,
            rule.source,
            rule.source_asof.astimezone(UTC).replace(tzinfo=None),
        )
        for rule in rules
    ]
    connection.execute("BEGIN TRANSACTION")
    try:
        before = connection.execute(
            "SELECT COUNT(*) FROM price_limit_rules"
        ).fetchone()[0]
        connection.executemany(
            """
            INSERT INTO price_limit_rules
                (exchange, board, security_status, effective_from, effective_to,
                 limit_pct, no_limit_first_sessions, tick_size, source, source_asof)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            rows,
        )
        after = connection.execute(
            "SELECT COUNT(*) FROM price_limit_rules"
        ).fetchone()[0]
        connection.execute("COMMIT")
        return int(after - before)
    except Exception:
        connection.execute("ROLLBACK")
        raise


def load_price_limit_rules(
    connection,
    *,
    exchange: str,
    board: str,
    security_status: str,
    trade_date: date,
    asof: datetime,
) -> list[PriceLimitRule]:
    """Load matching immutable rule versions available by the requested cutoff."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)
    rows = connection.execute(
        """
        SELECT exchange, board, security_status, effective_from, effective_to,
               limit_pct, no_limit_first_sessions, tick_size, source, source_asof
        FROM price_limit_rules
        WHERE exchange = ? AND board = ? AND security_status = ?
          AND effective_from <= ?
          AND (effective_to IS NULL OR effective_to >= ?)
          AND source_asof <= ?
          AND ingested_at <= ?
        ORDER BY source_asof
        """,
        [exchange, board, security_status, trade_date, trade_date, cutoff, cutoff],
    ).fetchall()
    return [
        PriceLimitRule(
            exchange=row[0],
            board=row[1],
            security_status=row[2],
            effective_from=row[3],
            effective_to=row[4],
            limit_pct=None if row[5] is None else Decimal(row[5]),
            no_limit_first_sessions=row[6],
            tick_size=Decimal(row[7]),
            source=row[8],
            source_asof=row[9].replace(tzinfo=UTC),
        )
        for row in rows
    ]


def import_price_limit_rules(
    connection,
    rules: Iterable[PriceLimitRule],
    *,
    source: str,
    batch_id: str,
    batch_size: int = 1_000,
) -> int:
    """Append price-limit rules in a bounded, atomic, batch-audited import."""
    source, batch_id = source.strip(), batch_id.strip()
    if not source or not batch_id:
        raise ValueError("source and batch_id cannot be empty")
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    started = datetime.now(UTC).replace(tzinfo=None)
    processed = 0
    connection.execute("BEGIN TRANSACTION")
    try:
        if connection.execute(
            "SELECT 1 FROM data_batches WHERE batch_id = ?", [batch_id]
        ).fetchone():
            raise ValueError(f"batch_id already exists: {batch_id}")
        connection.execute(
            """
            INSERT INTO data_batches (batch_id, dataset, source, status, started_at)
            VALUES (?, 'price_limit_rules', ?, 'running', ?)
            """,
            [batch_id, source, started],
        )
        chunk = {}
        sql = """
            INSERT INTO price_limit_rules (
                exchange, board, security_status, effective_from, effective_to,
                limit_pct, no_limit_first_sessions, tick_size, source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
        """
        for rule in rules:
            if rule.source != source:
                raise ValueError("all price-limit rules must match the import source")
            values = (
                rule.exchange.strip(),
                rule.board.strip().upper(),
                rule.security_status.strip().upper(),
                rule.effective_from,
                rule.effective_to,
                rule.limit_pct,
                rule.no_limit_first_sessions,
                rule.tick_size,
                source,
                rule.source_asof.astimezone(UTC).replace(tzinfo=None),
            )
            key = (
                values[0],
                values[1],
                values[2],
                values[3],
                values[8],
                values[9],
            )
            payload = values[4:8]
            existing = connection.execute(
                """
                SELECT effective_to, limit_pct, no_limit_first_sessions, tick_size
                FROM price_limit_rules
                WHERE exchange = ? AND board = ? AND security_status = ?
                  AND effective_from = ? AND source = ? AND source_asof = ?
                """,
                list(key),
            ).fetchone()
            if existing is not None and tuple(existing) != payload:
                raise ValueError(
                    "conflicting price-limit payload for the same source timestamp"
                )
            if key in chunk and chunk[key] != values:
                raise ValueError(
                    "conflicting price-limit payloads in the same source timestamp"
                )
            chunk[key] = values
            if len(chunk) >= batch_size:
                connection.executemany(sql, list(chunk.values()))
                processed += len(chunk)
                chunk.clear()
        if chunk:
            connection.executemany(sql, list(chunk.values()))
            processed += len(chunk)
        if processed == 0:
            raise ValueError("price-limit rule batch is empty")
        connection.execute(
            """
            UPDATE data_batches
            SET status='succeeded', finished_at=CURRENT_TIMESTAMP, row_count=?
            WHERE batch_id=?
            """,
            [processed, batch_id],
        )
        connection.execute("COMMIT")
        return processed
    except Exception as exc:
        connection.execute("ROLLBACK")
        try:
            connection.execute(
                """
                INSERT INTO data_batches (
                    batch_id, dataset, source, status, started_at, finished_at,
                    row_count, details_json
                ) VALUES (?, 'price_limit_rules', ?, 'failed', ?, CURRENT_TIMESTAMP, 0, ?)
                """,
                [
                    batch_id,
                    source,
                    started,
                    json.dumps({"error": str(exc)[:1000]}, ensure_ascii=False),
                ],
            )
        except duckdb.ConstraintException:
            pass
        raise


def _file_text(value: str | None, field: str) -> str:
    if value is None or not value.strip():
        raise ValueError(f"{field} cannot be empty")
    return value.strip()


def _file_date(value: str | None, field: str, *, required: bool = True) -> date | None:
    if value is None or not value.strip():
        if required:
            raise ValueError(f"{field} cannot be empty")
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date") from exc


def _file_timestamp(value: str | None, field: str) -> datetime:
    if value is None or not value.strip():
        raise ValueError(f"{field} is required")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must be timezone-aware")
    return parsed


def _file_decimal(value: str | None, field: str, *, optional: bool = False) -> Decimal | None:
    if value is None or not value.strip():
        if optional:
            return None
        raise ValueError(f"{field} is required")
    try:
        number = Decimal(value.strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a valid decimal") from exc
    if not number.is_finite():
        raise ValueError(f"{field} must be finite")
    return number


def _file_int(value: str | None, field: str) -> int:
    if value is None or not value.strip():
        raise ValueError(f"{field} is required")
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be an integer") from exc
    if str(number) != value.strip():
        raise ValueError(f"{field} must be an integer")
    return number


def import_price_limit_rules_file(
    connection,
    file_path: Path | str,
    *,
    source: str,
    batch_id: str,
    batch_size: int = 1_000,
    temp_directory: Path | str | None = None,
) -> int:
    """Stream normalized point-in-time price-limit rules from CSV or Parquet."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".csv", ".parquet", ".pq"}:
        raise ValueError("file_path must reference a .csv or .parquet file")
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")

    reader_config = {"memory_limit": "512MB", "threads": "2"}
    if temp_directory is not None:
        reader_temp = Path(temp_directory).expanduser().resolve()
        reader_temp.mkdir(parents=True, exist_ok=True)
        reader_config["temp_directory"] = str(reader_temp)
    reader = duckdb.connect(":memory:", config=reader_config)
    try:
        reader.execute("SET TimeZone = 'UTC'")
        reader_function = (
            "read_csv_auto(?, header = true, sample_size = 20480, all_varchar = true)"
            if path.suffix.lower() == ".csv"
            else "read_parquet(?)"
        )
        try:
            schema_cursor = reader.execute(
                f"SELECT * FROM {reader_function} LIMIT 0",
                [str(path)],
            )
        except duckdb.Error as exc:
            raise ValueError("Input file could not be read as CSV or Parquet.") from exc
        columns = {str(column[0]).casefold() for column in schema_cursor.description}
        required = {
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "no_limit_first_sessions",
            "tick_size",
            "source_asof",
        }
        missing = sorted(required - columns)
        if missing:
            raise ValueError(
                "Input file is missing required columns: " + ", ".join(missing)
            )
        selected = [
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "effective_to",
            "limit_pct",
            "no_limit_first_sessions",
            "tick_size",
            "source_asof",
        ]
        expressions = [
            f"CAST({name} AS VARCHAR)" if name in columns else "NULL::VARCHAR"
            for name in selected
        ]
        query = f"SELECT {', '.join(expressions)} FROM {reader_function}"
        try:
            cursor = reader.execute(query, [str(path)])
        except duckdb.Error as exc:
            raise ValueError(
                "Input file could not be streamed with the expected schema."
            ) from exc

        def iter_rules():
            while True:
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    break
                for raw in batch:
                    values = dict(zip(selected, raw, strict=True))
                    yield PriceLimitRule(
                        exchange=_file_text(values["exchange"], "exchange"),
                        board=_file_text(values["board"], "board"),
                        security_status=_file_text(
                            values["security_status"], "security_status"
                        ),
                        effective_from=_file_date(
                            values["effective_from"], "effective_from"
                        ),
                        effective_to=_file_date(
                            values["effective_to"], "effective_to", required=False
                        ),
                        limit_pct=_file_decimal(
                            values["limit_pct"], "limit_pct", optional=True
                        ),
                        no_limit_first_sessions=_file_int(
                            values["no_limit_first_sessions"],
                            "no_limit_first_sessions",
                        ),
                        tick_size=_file_decimal(values["tick_size"], "tick_size"),
                        source=source,
                        source_asof=_file_timestamp(
                            values["source_asof"], "source_asof"
                        ),
                    )

        return import_price_limit_rules(
            connection,
            iter_rules(),
            source=source,
            batch_id=batch_id,
            batch_size=batch_size,
        )
    finally:
        reader.close()
