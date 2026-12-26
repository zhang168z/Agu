from datetime import date, datetime
from decimal import Decimal

from agu.config import Settings
from agu.price_limits import (
    PriceLimitRule,
    load_price_limit_rules,
    persist_price_limit_rules,
)
from agu.storage import initialize_database


def test_price_limit_rule_versions_are_immutable_and_point_in_time(tmp_path):
    settings = Settings(tmp_path / "db", "INFO", 1, "512MB", 1, 1)
    connection = initialize_database(settings)
    try:
        old = PriceLimitRule(
            "SZ",
            "MAIN",
            "NORMAL",
            date(2023, 4, 10),
            None,
            Decimal("0.10"),
            5,
            Decimal("0.01"),
            "exchange",
            datetime.fromisoformat("2026-12-16T08:00:00+00:00"),
        )
        new = PriceLimitRule(
            "SZ",
            "MAIN",
            "NORMAL",
            date(2023, 4, 10),
            None,
            Decimal("0.12"),
            5,
            Decimal("0.01"),
            "exchange",
            datetime.fromisoformat("2026-12-17T08:00:00+00:00"),
        )
        assert persist_price_limit_rules(connection, [old, new]) == 2
        assert persist_price_limit_rules(connection, [old, new]) == 0
        connection.execute("UPDATE price_limit_rules SET ingested_at = source_asof")
        before = load_price_limit_rules(
            connection,
            exchange="SZ",
            board="MAIN",
            security_status="NORMAL",
            trade_date=date(2026, 12, 17),
            asof=datetime.fromisoformat("2026-12-16T23:00:00+00:00"),
        )
        after = load_price_limit_rules(
            connection,
            exchange="SZ",
            board="MAIN",
            security_status="NORMAL",
            trade_date=date(2026, 12, 17),
            asof=datetime.fromisoformat("2026-12-17T09:00:00+00:00"),
        )
        assert len(before) == 1
        assert before[0].limit_pct == Decimal("0.100000")
        assert len(after) == 2
    finally:
        connection.close()
