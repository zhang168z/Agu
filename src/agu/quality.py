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


def _target_stocks_cte(
    connection: duckdb.DuckDBPyConnection,
    *,
    start_date: date,
    end_date: date,
    cutoff: datetime,
    exchanges: tuple[str, ...],
) -> tuple[str | None, list[object]]:
    has_versioned = int(
        connection.execute("SELECT COUNT(*) FROM instrument_master_versions").fetchone()[0]
    ) > 0
    if has_versioned:
        cte = """
            target_master_eligible AS (
                SELECT instrument_id, exchange, instrument_type, list_date, delist_date,
                       source_asof, ingested_at, payload_hash
                FROM instrument_master_versions
                WHERE source_asof <= ? AND ingested_at <= ?
            ),
            target_master_ranked AS (
                SELECT *,
                       COUNT(DISTINCT payload_hash) OVER (
                           PARTITION BY instrument_id, source_asof
                       ) AS variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY instrument_id
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM target_master_eligible
            ),
            target_stocks AS (
                SELECT instrument_id, exchange, list_date, delist_date
                FROM target_master_ranked
                WHERE rn = 1
                  AND variants = 1
                  AND instrument_type = 'stock'
                  AND exchange IN (SELECT UNNEST(?))
                  AND (list_date IS NULL OR list_date <= ?)
                  AND (delist_date IS NULL OR delist_date >= ?)
            )
        """
        return cte, [cutoff, cutoff, list(exchanges), end_date, start_date]

    has_canonical = int(
        connection.execute("SELECT COUNT(*) FROM instrument_master").fetchone()[0]
    ) > 0
    if has_canonical:
        cte = """
            target_stocks AS (
                SELECT instrument_id, exchange, list_date, delist_date
                FROM instrument_master
                WHERE instrument_type = 'stock'
                  AND exchange IN (SELECT UNNEST(?))
                  AND (list_date IS NULL OR list_date <= ?)
                  AND (delist_date IS NULL OR delist_date >= ?)
            )
        """
        return cte, [list(exchanges), end_date, start_date]

    return None, []


def _open_sessions_cte(
    connection: duckdb.DuckDBPyConnection,
    *,
    start_date: date,
    end_date: date,
    cutoff: datetime,
    exchanges: tuple[str, ...],
) -> tuple[str, list[object]]:
    has_versioned = int(
        connection.execute("SELECT COUNT(*) FROM trade_calendar_versions").fetchone()[0]
    ) > 0
    if has_versioned:
        cte = """
            cal_eligible AS (
                SELECT exchange, trade_date, is_open, source_asof, ingested_at, payload_hash
                FROM trade_calendar_versions
                WHERE exchange IN (SELECT UNNEST(?))
                  AND trade_date BETWEEN ? AND ?
                  AND source_asof <= ? AND ingested_at <= ?
            ),
            cal_ranked AS (
                SELECT *,
                       COUNT(DISTINCT payload_hash) OVER (
                           PARTITION BY exchange, trade_date, source_asof
                       ) AS variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY exchange, trade_date
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM cal_eligible
            ),
            open_sessions AS (
                SELECT exchange, trade_date
                FROM cal_ranked
                WHERE rn = 1 AND variants = 1 AND is_open = TRUE
            )
        """
        return cte, [list(exchanges), start_date, end_date, cutoff, cutoff]

    cte = """
        open_sessions AS (
            SELECT exchange, trade_date
            FROM trade_calendar
            WHERE exchange IN (SELECT UNNEST(?))
              AND trade_date BETWEEN ? AND ?
              AND is_open = TRUE
        )
    """
    return cte, [list(exchanges), start_date, end_date]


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

    target_cte, target_params = _target_stocks_cte(
        connection,
        start_date=start_date,
        end_date=end_date,
        cutoff=cutoff,
        exchanges=normalized_exchanges,
    )
    sessions_cte, sessions_params = _open_sessions_cte(
        connection,
        start_date=start_date,
        end_date=end_date,
        cutoff=cutoff,
        exchanges=normalized_exchanges,
    )

    expected_sessions: int | None = None
    missing_sessions: int | None = None
    session_coverage_pct: float | None = None

    if target_cte is None:
        calendar_open_sessions = int(
            connection.execute(
                f"WITH {sessions_cte} SELECT COUNT(DISTINCT trade_date) FROM open_sessions",
                sessions_params,
            ).fetchone()[0]
        )
        target_instruments = covered_instruments
        instrument_coverage_pct = None
    else:
        (
            target_instruments,
            covered_in_target,
            calendar_open_sessions,
            expected_total,
            observed_in_expected,
        ) = connection.execute(
            base_sql
            + f", {target_cte}, {sessions_cte}"
            + """
            SELECT
                (SELECT COUNT(*) FROM target_stocks) AS target_instruments,
                (
                    SELECT COUNT(DISTINCT ls.instrument_id)
                    FROM latest_summary ls
                    JOIN target_stocks ts ON ts.instrument_id = ls.instrument_id
                    WHERE ls.variant_count = 1
                ) AS covered_in_target,
                (SELECT COUNT(DISTINCT trade_date) FROM open_sessions) AS calendar_open_sessions,
                (
                    SELECT COUNT(*)
                    FROM target_stocks ts
                    JOIN open_sessions os
                      ON os.exchange = ts.exchange
                     AND (ts.list_date IS NULL OR os.trade_date >= ts.list_date)
                     AND (ts.delist_date IS NULL OR os.trade_date <= ts.delist_date)
                ) AS expected_total,
                (
                    SELECT COUNT(*)
                    FROM latest_summary ls
                    JOIN target_stocks ts ON ts.instrument_id = ls.instrument_id
                    JOIN open_sessions os
                      ON os.exchange = ts.exchange
                     AND os.trade_date = ls.trade_date
                     AND (ts.list_date IS NULL OR os.trade_date >= ts.list_date)
                     AND (ts.delist_date IS NULL OR os.trade_date <= ts.delist_date)
                    WHERE ls.variant_count = 1
                ) AS observed_in_expected
            """,
            [*bar_params, *target_params, *sessions_params],
        ).fetchone()
        target_instruments = int(target_instruments)
        covered_in_target = int(covered_in_target)
        calendar_open_sessions = int(calendar_open_sessions)
        expected_total = int(expected_total)
        observed_in_expected = int(observed_in_expected)

        if target_instruments > 0:
            instrument_coverage_pct = round(
                covered_in_target / target_instruments * 100.0, 4
            )
        else:
            instrument_coverage_pct = None

        if calendar_open_sessions > 0 and expected_total > 0:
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
