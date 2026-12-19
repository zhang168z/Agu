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