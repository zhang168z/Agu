"""Deterministic data-quality checks for canonical daily market datasets."""

from __future__ import annotations

from dataclasses import asdict, dataclass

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
