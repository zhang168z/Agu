from datetime import date, timedelta

import pytest

from agu.walk_forward import WalkForwardFold, build_walk_forward_folds


def _sessions(count):
    start = date(2026, 1, 5)
    return tuple(start + timedelta(days=index) for index in range(count))


def test_expanding_walk_forward_windows_are_chronological_and_disjoint():
    sessions = _sessions(12)
    folds = build_walk_forward_folds(
        sessions, train_sessions=4, test_sessions=2
    )
    assert len(folds) == 4
    assert folds[0].train_sessions == sessions[:4]
    assert folds[0].test_sessions == sessions[4:6]
    assert folds[1].train_sessions == sessions[:6]
    assert folds[1].test_sessions == sessions[6:8]
    assert folds[0].test_end < folds[1].test_start
    assert all(fold.train_end < fold.test_start for fold in folds)


def test_rolling_walk_forward_windows_keep_fixed_training_length():
    sessions = _sessions(12)
    folds = build_walk_forward_folds(
        sessions, train_sessions=4, test_sessions=2, expanding=False
    )
    assert folds[0].train_sessions == sessions[:4]
    assert folds[1].train_sessions == sessions[2:6]
    assert all(len(fold.train_sessions) == 4 for fold in folds)


def test_walk_forward_step_can_leave_gaps_without_overlapping_tests():
    sessions = _sessions(15)
    folds = build_walk_forward_folds(
        sessions, train_sessions=3, test_sessions=2, step_sessions=4
    )
    assert folds[0].test_sessions == sessions[3:5]
    assert folds[1].test_sessions == sessions[7:9]
    assert folds[0].test_end < folds[1].test_start


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"train_sessions": 0, "test_sessions": 2}, "train_sessions"),
        ({"train_sessions": 2, "test_sessions": 0}, "test_sessions"),
        (
            {"train_sessions": 2, "test_sessions": 3, "step_sessions": 2},
            "step_sessions",
        ),
    ],
)
def test_walk_forward_rejects_invalid_window_sizes(kwargs, message):
    with pytest.raises(ValueError, match=message):
        build_walk_forward_folds(_sessions(10), **kwargs)


def test_walk_forward_rejects_unsorted_or_duplicate_sessions():
    sessions = _sessions(5)
    with pytest.raises(ValueError, match="unique and strictly increasing"):
        build_walk_forward_folds(
            (sessions[0], sessions[2], sessions[1]),
            train_sessions=1,
            test_sessions=1,
        )
    with pytest.raises(ValueError, match="unique and strictly increasing"):
        build_walk_forward_folds(
            (sessions[0], sessions[1], sessions[1]),
            train_sessions=1,
            test_sessions=1,
        )


def test_walk_forward_requires_at_least_one_complete_test_window():
    with pytest.raises(ValueError, match="at least 6 sessions"):
        build_walk_forward_folds(
            _sessions(5), train_sessions=4, test_sessions=2
        )


def test_fold_value_object_rejects_overlapping_training_and_test_data():
    sessions = _sessions(3)
    with pytest.raises(ValueError, match="end before"):
        WalkForwardFold(
            fold_number=1,
            train_sessions=sessions[:2],
            test_sessions=sessions[1:],
        )

def test_fixed_parameter_runner_chains_disjoint_oos_returns(monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace

    import agu.technical_strategy as technical_strategy
    from agu.backtest import DailyEquitySnapshot
    from agu.walk_forward import run_technical_momentum_walk_forward

    sessions = _sessions(9)
    calls = []

    def fake_load_sessions(*args, **kwargs):
        return sessions

    def fake_run(connection, **kwargs):
        calls.append(kwargs)
        fold_sessions = tuple(
            session
            for session in sessions
            if kwargs["start_date"] <= session <= kwargs["end_date"]
        )
        curve = tuple(
            DailyEquitySnapshot(
                trade_date=session,
                cash=Decimal("10000"),
                market_value=Decimal("0"),
                equity=Decimal("10000") * (Decimal("1.1") ** index),
                stale_position_count=0,
                unpriced_position_count=0,
            )
            for index, session in enumerate(fold_sessions)
        )
        return SimpleNamespace(
            result=SimpleNamespace(equity_curve=curve),
            execution_data=SimpleNamespace(sessions=fold_sessions),
            signal_schedule=SimpleNamespace(audits=(), entry_candidates=()),
        )

    monkeypatch.setattr(technical_strategy, "load_a_share_sessions", fake_load_sessions)
    monkeypatch.setattr(technical_strategy, "run_technical_momentum_backtest", fake_run)
    monkeypatch.setattr(
        "agu.backtest_data.MAX_EXECUTION_SESSIONS",
        250,
    )
    result = run_technical_momentum_walk_forward(
        object(),
        start_date=sessions[0],
        end_date=sessions[-1],
        data_asof=None,
        backtest_config=object(),
        strategy_config=SimpleNamespace(
            exchanges=("SH",),
            lookback_sessions=3,
        ),
        train_sessions=3,
        test_sessions=2,
        expanding=True,
    )

    assert len(result.folds) == 3
    assert [call["signal_start_date"] for call in calls] == [
        sessions[3],
        sessions[5],
        sessions[7],
    ]
    assert all(call["metrics_start_date"] == call["signal_start_date"] for call in calls)
    assert [point.fold_number for point in result.stitched_equity_curve] == [
        1, 1, 2, 2, 3, 3
    ]
    assert result.stitched_total_return_pct == (
        Decimal("1.1") ** 6 - Decimal("1")
    ) * Decimal("100")
    assert result.stitched_max_drawdown_pct == Decimal("0")
    assert "does not train" in " ".join(result.assumptions)


def test_stitched_drawdown_includes_initial_oos_baseline(monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace

    import agu.technical_strategy as technical_strategy
    from agu.backtest import DailyEquitySnapshot
    from agu.walk_forward import run_technical_momentum_walk_forward

    sessions = _sessions(5)

    def fake_load_sessions(*args, **kwargs):
        return sessions

    def fake_run(connection, **kwargs):
        values = [Decimal("10000"), Decimal("10000"), Decimal("10000"),
                  Decimal("9000"), Decimal("9900")]
        curve = tuple(
            DailyEquitySnapshot(
                trade_date=session,
                cash=Decimal("10000"),
                market_value=Decimal("0"),
                equity=values[index],
                stale_position_count=0,
                unpriced_position_count=0,
            )
            for index, session in enumerate(sessions)
        )
        return SimpleNamespace(
            result=SimpleNamespace(equity_curve=curve),
            execution_data=SimpleNamespace(sessions=sessions),
            signal_schedule=SimpleNamespace(audits=(), entry_candidates=()),
        )

    monkeypatch.setattr(technical_strategy, "load_a_share_sessions", fake_load_sessions)
    monkeypatch.setattr(technical_strategy, "run_technical_momentum_backtest", fake_run)
    result = run_technical_momentum_walk_forward(
        object(),
        start_date=sessions[0],
        end_date=sessions[-1],
        data_asof=None,
        backtest_config=object(),
        strategy_config=SimpleNamespace(exchanges=("SH",), lookback_sessions=3),
        train_sessions=3,
        test_sessions=2,
    )

    assert result.stitched_total_return_pct == Decimal("-1.00")
    assert result.stitched_max_drawdown_pct == Decimal("10.0")
