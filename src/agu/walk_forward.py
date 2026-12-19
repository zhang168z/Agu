"""Leakage-safe chronological window planning for walk-forward research."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class WalkForwardFold:
    """One chronological training window followed by a disjoint test window."""

    fold_number: int
    train_sessions: tuple[date, ...]
    test_sessions: tuple[date, ...]

    def __post_init__(self) -> None:
        if self.fold_number < 1:
            raise ValueError("fold_number must be positive")
        if not self.train_sessions or not self.test_sessions:
            raise ValueError("training and test windows cannot be empty")
        if tuple(sorted(set(self.train_sessions))) != self.train_sessions:
            raise ValueError("training sessions must be unique and increasing")
        if tuple(sorted(set(self.test_sessions))) != self.test_sessions:
            raise ValueError("test sessions must be unique and increasing")
        if self.train_sessions[-1] >= self.test_sessions[0]:
            raise ValueError("training sessions must end before the test window starts")

    @property
    def train_start(self) -> date:
        return self.train_sessions[0]

    @property
    def train_end(self) -> date:
        return self.train_sessions[-1]

    @property
    def test_start(self) -> date:
        return self.test_sessions[0]

    @property
    def test_end(self) -> date:
        return self.test_sessions[-1]


def build_walk_forward_folds(
    sessions: Sequence[date],
    *,
    train_sessions: int,
    test_sessions: int,
    step_sessions: int | None = None,
    expanding: bool = True,
) -> tuple[WalkForwardFold, ...]:
    """Build non-overlapping chronological train/test windows.

    Expanding mode retains all earlier sessions in each subsequent training
    window; rolling mode retains exactly train_sessions observations.
    step_sessions defaults to the test-window length and cannot be shorter,
    preventing duplicate out-of-sample observations across folds.

    This function only partitions time. It does not fit parameters, execute a
    strategy, or calculate performance metrics.
    """
    ordered = tuple(sessions)
    if not ordered:
        raise ValueError("sessions cannot be empty")
    if tuple(sorted(set(ordered))) != ordered:
        raise ValueError("sessions must be unique and strictly increasing")
    if train_sessions < 1:
        raise ValueError("train_sessions must be positive")
    if test_sessions < 1:
        raise ValueError("test_sessions must be positive")
    step = test_sessions if step_sessions is None else step_sessions
    if step < test_sessions:
        raise ValueError("step_sessions cannot be shorter than test_sessions")

    folds: list[WalkForwardFold] = []
    test_start = train_sessions
    while test_start + test_sessions <= len(ordered):
        train_start = 0 if expanding else test_start - train_sessions
        folds.append(
            WalkForwardFold(
                fold_number=len(folds) + 1,
                train_sessions=ordered[train_start:test_start],
                test_sessions=ordered[test_start : test_start + test_sessions],
            )
        )
        test_start += step

    if not folds:
        required = train_sessions + test_sessions
        raise ValueError(
            f"at least {required} sessions are required to build one walk-forward fold"
        )
    return tuple(folds)