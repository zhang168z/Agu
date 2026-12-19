"""Leakage-safe chronological window planning for walk-forward research."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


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


@dataclass(frozen=True, slots=True)
class WalkForwardEquityPoint:
    """One chained out-of-sample observation, indexed from 100 at the first fold."""

    trade_date: date
    fold_number: int
    equity_index: Decimal | None


@dataclass(frozen=True, slots=True)
class WalkForwardFoldEvaluation:
    """A single fixed-parameter fold result; training sessions are warmup only."""

    fold: WalkForwardFold
    strategy_result: object


@dataclass(frozen=True, slots=True)
class WalkForwardEvaluation:
    folds: tuple[WalkForwardFoldEvaluation, ...]
    stitched_equity_curve: tuple[WalkForwardEquityPoint, ...]
    stitched_total_return_pct: Decimal | None
    stitched_max_drawdown_pct: Decimal | None
    assumptions: tuple[str, ...]


def run_technical_momentum_walk_forward(
    connection,
    *,
    start_date: date,
    end_date: date,
    data_asof: datetime,
    backtest_config,
    strategy_config,
    train_sessions: int,
    test_sessions: int,
    step_sessions: int | None = None,
    expanding: bool = True,
) -> WalkForwardEvaluation:
    """Run fixed-parameter technical momentum folds and report stitched OOS results.

    Training windows are indicator warmup only: no orders are generated before
    each fold's test_start. Each fold starts with fresh initial cash. OOS metrics
    use the immediately preceding close as the baseline, and test windows cannot
    overlap. This is evaluation, not parameter fitting or optimization.
    """
    from agu.backtest_data import MAX_EXECUTION_SESSIONS
    from agu.technical_strategy import (
        load_a_share_sessions,
        run_technical_momentum_backtest,
    )

    sessions = load_a_share_sessions(
        connection,
        start_date=start_date,
        end_date=end_date,
        asof=data_asof,
        exchanges=strategy_config.exchanges,
    )
    if len(sessions) > MAX_EXECUTION_SESSIONS:
        raise ValueError(
            f"walk-forward evaluation is limited to {MAX_EXECUTION_SESSIONS} sessions"
        )
    folds = build_walk_forward_folds(
        sessions,
        train_sessions=train_sessions,
        test_sessions=test_sessions,
        step_sessions=step_sessions,
        expanding=expanding,
    )
    if any(len(fold.train_sessions) < strategy_config.lookback_sessions for fold in folds):
        raise ValueError(
            "every training window must contain at least strategy lookback_sessions "
            "for indicator warmup"
        )

    evaluations: list[WalkForwardFoldEvaluation] = []
    stitched: list[WalkForwardEquityPoint] = []
    chained_index: Decimal | None = Decimal("100")
    previous_equity: Decimal | None = None

    for fold in folds:
        strategy_result = run_technical_momentum_backtest(
            connection,
            start_date=fold.train_start,
            end_date=fold.test_end,
            data_asof=data_asof,
            backtest_config=backtest_config,
            strategy_config=strategy_config,
            signal_start_date=fold.test_start,
            metrics_start_date=fold.test_start,
        )
        curve = strategy_result.result.equity_curve
        test_start_index = next(
            index
            for index, snapshot in enumerate(curve)
            if snapshot.trade_date == fold.test_start
        )
        if test_start_index == 0:
            raise ValueError("fold test window has no preceding equity baseline")
        baseline = curve[test_start_index - 1].equity
        if baseline is None or baseline <= 0:
            chained_index = None
            previous_equity = None
        else:
            previous_equity = baseline

        for snapshot in curve[test_start_index:]:
            if snapshot.equity is None or previous_equity is None or previous_equity <= 0:
                chained_index = None
            elif chained_index is not None:
                chained_index *= snapshot.equity / previous_equity
            stitched.append(
                WalkForwardEquityPoint(
                    trade_date=snapshot.trade_date,
                    fold_number=fold.fold_number,
                    equity_index=chained_index,
                )
            )
            previous_equity = snapshot.equity
        evaluations.append(
            WalkForwardFoldEvaluation(
                fold=fold,
                strategy_result=strategy_result,
            )
        )

    index_values = [
        point.equity_index
        for point in stitched
        if point.equity_index is not None
    ]
    complete_curve = len(index_values) == len(stitched) and bool(index_values)
    total_return = (
        (index_values[-1] / Decimal("100") - Decimal("1")) * Decimal("100")
        if complete_curve
        else None
    )
    peak: Decimal | None = Decimal("100") if complete_curve else None
    drawdown = Decimal("0")
    for value in index_values:
        peak = value if peak is None else max(peak, value)
        drawdown = max(drawdown, (Decimal("1") - value / peak) * Decimal("100"))
    return WalkForwardEvaluation(
        folds=tuple(evaluations),
        stitched_equity_curve=tuple(stitched),
        stitched_total_return_pct=total_return,
        stitched_max_drawdown_pct=drawdown if complete_curve else None,
        assumptions=(
            "This runner evaluates fixed strategy parameters; it does not train, "
            "fit, or optimize parameters on the training window.",
            "Training sessions are used only to warm up point-in-time indicators; "
            "the portfolio starts with fresh initial cash at each test boundary.",
            "OOS returns are chained fold by fold from the equity close immediately "
            "before each test window; test windows are disjoint.",
            "Each fold independently loads at most 250 sessions and 1,000 candidate "
            "instruments under the existing execution-data limits.",
            "If any OOS equity observation is unavailable, stitched total return "
            "and maximum drawdown are withheld rather than interpolated.",
        ),
    )
