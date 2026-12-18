from datetime import date
from types import SimpleNamespace

import duckdb
import pytest

from agu.pattern_forward import evaluate_forward_returns


def test_forward_returns_count_exchange_sessions_and_keep_missing_bars_unavailable():
    connection = duckdb.connect(":memory:")
    try:
        connection.execute(
            "CREATE TABLE trade_calendar (exchange VARCHAR, trade_date DATE, is_open BOOLEAN)"
        )
        connection.execute(
            "CREATE TABLE daily_bars (instrument_id VARCHAR, trade_date DATE, close DOUBLE)"
        )
        sessions = [
            date(2026, 1, 5),
            date(2026, 1, 6),
            date(2026, 1, 7),
            date(2026, 1, 8),
            date(2026, 1, 9),
        ]
        connection.executemany(
            "INSERT INTO trade_calendar VALUES ('SH', ?, TRUE)",
            [(session,) for session in sessions],
        )
        connection.executemany(
            "INSERT INTO daily_bars VALUES ('600000.SH', ?, ?)",
            [
                (sessions[0], 10.0),
                (sessions[1], 11.0),
                (sessions[2], 12.0),
                # The third future exchange session intentionally has no bar.
                (sessions[4], 15.0),
            ],
        )
        match = SimpleNamespace(
            instrument_id="600000.SH",
            exchange="SH",
            end_date=sessions[0],
        )

        result = evaluate_forward_returns(
            connection, [match], horizons=(1, 2, 3, 4)
        )

        assert result.outcomes[0].returns_pct == {
            1: 10.0,
            2: 20.0,
            3: None,
            4: 50.0,
        }
        assert [item.observations for item in result.summaries] == [1, 1, 0, 1]
        assert result.summaries[2].mean_return_pct is None
        assert result.summaries[0].positive_rate_pct == 100.0
    finally:
        connection.close()


@pytest.mark.parametrize("horizons", [(), (0,), (251,), (5, 5), (True,)])
def test_forward_evaluation_rejects_invalid_horizons(horizons):
    connection = duckdb.connect(":memory:")
    try:
        with pytest.raises(ValueError):
            evaluate_forward_returns(connection, [], horizons=horizons)
    finally:
        connection.close()
