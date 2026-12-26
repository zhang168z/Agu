"""Deterministic data-quality and coverage checks for daily market datasets."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime

import duckdb


@dataclass(frozen=True, slots=True)
class QualityCheck:
    name: str
    passed: bool
    failures: int
    description: str


@dataclass(frozen=True, slots=True)
class QualityReport:
    dataset: str
    row_count: int
    checks: tuple[QualityCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    def to_dict(self) -> dict:
        return {
            "dataset": self.dataset,
            "row_count": self.row_count,
            "passed": self.passed,
            "checks": [asdict(check) for check in self.checks],
        }


@dataclass(frozen=True, slots=True)
class AmbiguousBarKey:
    instrument_id: str
    trade_date: date
    source_asof: datetime
    variant_count: int


@dataclass(frozen=True, slots=True)
class DailyBarCoverageReport:
    source: str
    start_date: date
    end_date: date
    asof: datetime
    target_instruments: int
    covered_instruments: int
    instrument_coverage_pct: float | None
    calendar_open_sessions: int
    expected_instrument_sessions: int | None
    observed_unambiguous_bars: int
    missing_instrument_sessions: int | None
    session_coverage_pct: float | None
    ambiguous_key_count: int
    ambiguous_samples: tuple[AmbiguousBarKey, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "asof": self.asof.isoformat(),
            "target_instruments": self.target_instruments,
            "covered_instruments": self.covered_instruments,
            "instrument_coverage_pct": self.instrument_coverage_pct,
            "calendar_open_sessions": self.calendar_open_sessions,
            "expected_instrument_sessions": self.expected_instrument_sessions,
            "observed_unambiguous_bars": self.observed_unambiguous_bars,
            "missing_instrument_sessions": self.missing_instrument_sessions,
            "session_coverage_pct": self.session_coverage_pct,
            "ambiguous_key_count": self.ambiguous_key_count,
            "ambiguous_samples": [
                {
                    "instrument_id": item.instrument_id,
                    "trade_date": item.trade_date.isoformat(),
                    "source_asof": item.source_asof.isoformat(),
                    "variant_count": item.variant_count,
                }
                for item in self.ambiguous_samples
            ],
        }


def daily_bar_quality_report(connection: duckdb.DuckDBPyConnection) -> QualityReport:
    row_count = int(connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0])
    checks = (
        (
            "positive_ohlc",
            "OHLC values must be positive",
            "SELECT COUNT(*) FROM daily_bars WHERE least(open, high, low, close) <= 0",
        ),
        (
            "ohlc_order",
            "High/low must contain open and close",
            """SELECT COUNT(*) FROM daily_bars
               WHERE high < greatest(open, close, low)
                  OR low > least(open, close, high)""",
        ),
        ("nonnegative_volume", "Volume must not be negative",
         "SELECT COUNT(*) FROM daily_bars WHERE volume < 0"),
        ("source_present", "Every row must identify its source",
         "SELECT COUNT(*) FROM daily_bars WHERE source IS NULL OR trim(source) = ''"),
    )
    results = []
    for name, description, sql in checks:
        failures = int(connection.execute(sql).fetchone()[0])
        results.append(QualityCheck(name, failures == 0, failures, description))
    return QualityReport("daily_bars", row_count, tuple(results))


def _load_target_stocks(
    connection: duckdb.DuckDBPyConnection,
    *,
    start_date: date,
    end_date: date,
    cutoff: datetime,
    exchanges: tuple[str, ...],
) -> tuple[dict[str, tuple[str, date | None, date | None]], bool]:
    has_versioned = int(
        connection.execute("SELECT COUNT(*) FROM instrument_master_versions").fetchone()[0]
    ) > 0
    if has_versioned:
        rows = connection.execute(
            """
            WITH eligible AS (
                SELECT instrument_id, exchange, instrument_type, list_date, delist_date,
                       source_asof, ingested_at, payload_hash
                FROM instrument_master_versions
                WHERE source_asof <= ? AND ingested_at <= ?
            ),
            ranked AS (
                SELECT *,
                       COUNT(DISTINCT payload_hash) OVER (
                           PARTITION BY instrument_id, source_asof
                       ) AS variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY instrument_id
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM eligible
            )
            SELECT instrument_id, exchange, list_date, delist_date
            FROM ranked
            WHERE rn = 1
              AND variants = 1
              AND instrument_type = 'stock'
              AND exchange IN (SELECT UNNEST(?))
              AND (list_date IS NULL OR list_date <= ?)
              AND (delist_date IS NULL OR delist_date >= ?)
            """,
            [cutoff, cutoff, list(exchanges), end_date, start_date],
        ).fetchall()
        return {r[0]: (r[1], r[2], r[3]) for r in rows}, True

    has_canonical = int(
        connection.execute("SELECT COUNT(*) FROM instrument_master").fetchone()[0]
    ) > 0
    if has_canonical:
        rows = connection.execute(
            """
            SELECT instrument_id, exchange, list_date, delist_date
            FROM instrument_master
            WHERE instrument_type = 'stock'
              AND exchange IN (SELECT UNNEST(?))
              AND (list_date IS NULL OR list_date <= ?)
              AND (delist_date IS NULL OR delist_date >= ?)
            """,
            [list(exchanges), end_date, start_date],
        ).fetchall()
        return {r[0]: (r[1], r[2], r[3]) for r in rows}, True

    return {}, False


def _load_open_sessions_by_exchange(
    connection: duckdb.DuckDBPyConnection,
    *,
    start_date: date,
    end_date: date,
    cutoff: datetime,
    exchanges: tuple[str, ...],
) -> dict[str, tuple[date, ...]]:
    has_versioned = int(
        connection.execute("SELECT COUNT(*) FROM trade_calendar_versions").fetchone()[0]
    ) > 0
    if has_versioned:
        rows = connection.execute(
            """
            WITH eligible AS (
                SELECT exchange, trade_date, is_open, source_asof, ingested_at, payload_hash
                FROM trade_calendar_versions
                WHERE exchange IN (SELECT UNNEST(?))
                  AND trade_date BETWEEN ? AND ?
                  AND source_asof <= ? AND ingested_at <= ?
            ),
            ranked AS (
                SELECT *,
                       COUNT(DISTINCT payload_hash) OVER (
                           PARTITION BY exchange, trade_date, source_asof
                       ) AS variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY exchange, trade_date
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM eligible
            )
            SELECT exchange, trade_date
            FROM ranked
            WHERE rn = 1 AND variants = 1 AND is_open = TRUE
            ORDER BY exchange, trade_date
            """,
            [list(exchanges), start_date, end_date, cutoff, cutoff],
        ).fetchall()
    else:
        rows = connection.execute(
            """
            SELECT exchange, trade_date
            FROM trade_calendar
            WHERE exchange IN (SELECT UNNEST(?))
              AND trade_date BETWEEN ? AND ?
              AND is_open = TRUE
            ORDER BY exchange, trade_date
            """,
            [list(exchanges), start_date, end_date],
        ).fetchall()

    sessions: dict[str, list[date]] = {}
    for exchange, trade_date in rows:
        sessions.setdefault(str(exchange), []).append(trade_date)
    return {exchange: tuple(dates) for exchange, dates in sessions.items()}


def daily_bar_coverage_report(
    connection: duckdb.DuckDBPyConnection,
    *,
    source: str,
    start_date: date,
    end_date: date,
    asof: datetime | None = None,
    exchanges: Sequence[str] = ("SH", "SZ"),
) -> DailyBarCoverageReport:
    """Measure source-scoped daily-bar coverage and same-timestamp conflicts.

    Never fabricates a full-market denominator when instrument-master or
    exchange-calendar data is absent.
    """
    normalized_source = source.strip()
    if not normalized_source:
        raise ValueError("source cannot be empty")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    normalized_exchanges = tuple(
        dict.fromkeys(item.strip().upper() for item in exchanges if item.strip())
    )
    if not normalized_exchanges:
        raise ValueError("exchanges must contain at least one exchange")
    effective_asof = datetime.now(UTC) if asof is None else asof
    if effective_asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    effective_asof_utc = effective_asof.astimezone(UTC)
    cutoff = effective_asof_utc.replace(tzinfo=None)

    base_sql = """
        WITH eligible AS (
            SELECT instrument_id, trade_date, source_asof, payload_hash
            FROM daily_bar_versions
            WHERE source = ?
              AND trade_date BETWEEN ? AND ?
              AND source_asof <= ?
              AND ingested_at <= ?
        ),
        latest_ts AS (
            SELECT instrument_id, trade_date, MAX(source_asof) AS latest_asof
            FROM eligible
            GROUP BY instrument_id, trade_date
        ),
        latest_summary AS (
            SELECT e.instrument_id,
                   e.trade_date,
                   t.latest_asof AS source_asof,
                   COUNT(DISTINCT e.payload_hash) AS variant_count
            FROM eligible e
            JOIN latest_ts t
              ON t.instrument_id = e.instrument_id
             AND t.trade_date = e.trade_date
             AND t.latest_asof = e.source_asof
            GROUP BY e.instrument_id, e.trade_date, t.latest_asof
        )
    """
    bar_params: list[object] = [normalized_source, start_date, end_date, cutoff, cutoff]

    observed_unambiguous, ambiguous_count, covered_instruments = connection.execute(
        base_sql
        + """
        SELECT
            COALESCE(SUM(CASE WHEN variant_count = 1 THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN variant_count > 1 THEN 1 ELSE 0 END), 0),
            COUNT(DISTINCT CASE WHEN variant_count = 1 THEN instrument_id END)
        FROM latest_summary
        """,
        bar_params,
    ).fetchone()
    observed_unambiguous = int(observed_unambiguous)
    ambiguous_count = int(ambiguous_count)
    covered_instruments = int(covered_instruments)

    sample_rows = connection.execute(
        base_sql
        + """
        SELECT instrument_id, trade_date, source_asof, variant_count
        FROM latest_summary
        WHERE variant_count > 1
        ORDER BY trade_date DESC, instrument_id
        LIMIT 20
        """,
        bar_params,
    ).fetchall()
    ambiguous_samples = tuple(
        AmbiguousBarKey(
            instrument_id=str(row[0]),
            trade_date=row[1],
            source_asof=row[2].replace(tzinfo=UTC),
            variant_count=int(row[3]),
        )
        for row in sample_rows
    )

    stocks, has_master = _load_target_stocks(
        connection,
        start_date=start_date,
        end_date=end_date,
        cutoff=cutoff,
        exchanges=normalized_exchanges,
    )
    sessions_by_exchange = _load_open_sessions_by_exchange(
        connection,
        start_date=start_date,
        end_date=end_date,
        cutoff=cutoff,
        exchanges=normalized_exchanges,
    )
    all_open_sessions = sorted(
        {d for dates in sessions_by_exchange.values() for d in dates}
    )
    calendar_open_sessions = len(all_open_sessions)

    if has_master:
        target_instruments = len(stocks)
        if target_instruments > 0:
            covered_in_target = int(
                connection.execute(
                    base_sql
                    + """
                    SELECT COUNT(DISTINCT instrument_id)
                    FROM latest_summary
                    WHERE variant_count = 1
                      AND instrument_id IN (SELECT UNNEST(?))
                    """,
                    [*bar_params, list(stocks.keys())],
                ).fetchone()[0]
            )
            instrument_coverage_pct = round(
                covered_in_target / target_instruments * 100.0, 4
            )
        else:
            instrument_coverage_pct = None
    else:
        target_instruments = covered_instruments
        instrument_coverage_pct = None

    expected_sessions: int | None = None
    missing_sessions: int | None = None
    session_coverage_pct: float | None = None
    if has_master and calendar_open_sessions > 0:
        expected_total = 0
        observed_in_expected = 0
        expected_by_instrument: dict[str, set[date]] = {}
        for instrument_id, (exchange, list_date, delist_date) in stocks.items():
            exchange_sessions = sessions_by_exchange.get(exchange, ())
            active_dates = {
                d
                for d in exchange_sessions
                if (list_date is None or d >= list_date)
                and (delist_date is None or d <= delist_date)
            }
            if active_dates:
                expected_by_instrument[instrument_id] = active_dates
                expected_total += len(active_dates)

        if expected_total > 0:
            observed_rows = connection.execute(
                base_sql
                + """
                SELECT instrument_id, trade_date
                FROM latest_summary
                WHERE variant_count = 1
                  AND instrument_id IN (SELECT UNNEST(?))
                """,
                [*bar_params, list(expected_by_instrument.keys())],
            ).fetchall()
            for inst_id, t_date in observed_rows:
                if t_date in expected_by_instrument.get(str(inst_id), set()):
                    observed_in_expected += 1
            expected_sessions = expected_total
            missing_sessions = max(expected_total - observed_in_expected, 0)
            session_coverage_pct = round(
                observed_in_expected / expected_total * 100.0, 4
            )

    return DailyBarCoverageReport(
        source=normalized_source,
        start_date=start_date,
        end_date=end_date,
        asof=effective_asof_utc,
        target_instruments=target_instruments,
        covered_instruments=covered_instruments,
        instrument_coverage_pct=instrument_coverage_pct,
        calendar_open_sessions=calendar_open_sessions,
        expected_instrument_sessions=expected_sessions,
        observed_unambiguous_bars=observed_unambiguous,
        missing_instrument_sessions=missing_sessions,
        session_coverage_pct=session_coverage_pct,
        ambiguous_key_count=ambiguous_count,
        ambiguous_samples=ambiguous_samples,
    )
