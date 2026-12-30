"""Three beginner comparison strategies replayed on Agu's ``run_backtest`` engine."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import Any

import duckdb

from agu.backtest import BacktestConfig, BacktestOrder, BacktestSessionState, run_backtest
from agu.execution import DailyExecutionBar, ExecutionCostConfig, OrderRequest, OrderSide
from agu.price_limits import LimitState
from agu.review_engine import (
    StockFeature,
    load_concept_memberships,
    load_features,
    load_sector_daily_pct,
    score_themes_on_window,
)

DEFAULT_COSTS = ExecutionCostConfig(
    commission_rate=Decimal("0.00025"),
    minimum_commission=Decimal("5"),
    stamp_tax_rate=Decimal("0.0005"),
    transfer_fee_rate=Decimal("0.00001"),
    slippage_bps=Decimal("10"),
)

BIAS_WARNINGS = [
    "前视偏差：概念板块成分使用的是最新快照名单，回放历史可能高估主线策略收益。",
    "成交近似：日线无法还原盘中封板时刻，龙头接力（B）采用次日开盘价买入近似。",
    "前复权与市值近似：历史日线采用腾讯前复权（qfq），除权前涨停价可能有极小舍入误差；历史市值按最新股本估算。",
    "回测结果仅用于横向对比三种风格，不构成收益承诺或投资建议。",
]

STRATEGY_META = {
    "A": {
        "id": "A",
        "name": "主线中军回踩",
        "buy_rule": "主线容量中军，收盘在 5 日线上方 1.5% 以内，5 日涨幅 > 0",
        "sell_rule": "收盘跌破 10 日线，或持有满 10 个交易日",
    },
    "B": {
        "id": "B",
        "name": "龙头接力（2进3近似）",
        "buy_rule": "主线内当日 2 连板且非一字板，次日开盘尝试买入",
        "sell_rule": "次日收盘未涨停即卖，或浮亏达 7% 止损",
    },
    "C": {
        "id": "C",
        "name": "主线趋势突破",
        "buy_rule": "主线成员，收盘创 20 日新高，成交额 > 5 日均额 1.5 倍，市值 ≥ 50 亿",
        "sell_rule": "收盘跌破 20 日线，或从持仓后最高收盘回撤 10%",
    },
}


def _to_limit_state(raw: str) -> LimitState:
    return {
        "limit_up": LimitState.LIMIT_UP,
        "one_word_up": LimitState.ONE_WORD_LIMIT_UP,
        "touched_up": LimitState.TOUCHED_UP_UNSEALED,
        "limit_down": LimitState.LIMIT_DOWN,
        "normal": LimitState.NORMAL,
    }.get(raw, LimitState.UNKNOWN)


def _to_exec_bar(f: StockFeature) -> DailyExecutionBar:
    hi = Decimal(str(round(max(f.high, f.open_price, f.close, f.low), 2)))
    lo = Decimal(str(round(min(f.low, f.open_price, f.close, f.high), 2)))
    op = Decimal(str(round(f.open_price, 2)))
    cl = Decimal(str(round(f.close, 2)))
    state = _to_limit_state(f.limit_state)
    upper = Decimal(str(round(f.upper_limit, 2))) if f.upper_limit is not None else None
    lower = Decimal(str(round(f.lower_limit, 2))) if f.lower_limit is not None else None
    if state not in {LimitState.NO_LIMIT, LimitState.UNKNOWN} and (upper is None or lower is None):
        state = LimitState.UNKNOWN
    if upper is not None and lower is not None and upper <= lower:
        state = LimitState.UNKNOWN
        upper = None
        lower = None
    return DailyExecutionBar(
        instrument_id=f.instrument_id,
        trade_date=f.trade_date,
        open_price=op,
        high=hi,
        low=lo,
        close=cl,
        volume=max(0, f.volume),
        tick_size=Decimal("0.01"),
        limit_state=state,
        upper_limit=upper,
        lower_limit=lower,
        suspended=(f.volume == 0),
    )


def _select_candidates(
    strategy_id: str,
    day_map: dict[str, StockFeature],
    mainline_ids: set[str],
    sector_members: dict[str, list[str]],
) -> list[str]:
    in_mainline: set[str] = set()
    core_ids: set[str] = set()
    for sid in mainline_ids:
        members = [day_map[i] for i in sector_members.get(sid, []) if i in day_map]
        if not members:
            continue
        for m in members:
            in_mainline.add(m.instrument_id)
        if strategy_id == "A":
            top3 = {
                x.instrument_id for x in sorted(members, key=lambda x: x.turnover, reverse=True)[:3]
            }
            for m in members:
                if (
                    m.instrument_id in top3
                    and (m.float_mv or 0) >= 200.0
                    and m.ma5 is not None
                    and m.ma10 is not None
                    and m.close > m.ma5
                    and m.close > m.ma10
                ):
                    core_ids.add(m.instrument_id)

    hits: list[StockFeature] = []
    if strategy_id == "A":
        for iid in core_ids:
            f = day_map[iid]
            if f.ma5 and f.close <= f.ma5 * 1.015 and (f.ret_5d or 0) > 0:
                hits.append(f)
        hits.sort(key=lambda x: x.turnover, reverse=True)
    elif strategy_id == "B":
        for iid in in_mainline:
            f = day_map[iid]
            if f.streak == 2 and f.limit_state == "limit_up":
                hits.append(f)
        hits.sort(key=lambda x: x.turnover, reverse=True)
    elif strategy_id == "C":
        for iid in in_mainline:
            f = day_map[iid]
            if (
                f.high_20d is not None
                and f.close > f.high_20d
                and f.turnover_ma5
                and f.turnover > f.turnover_ma5 * 1.5
                and (f.float_mv or 0) >= 50.0
            ):
                hits.append(f)
        hits.sort(key=lambda x: x.turnover, reverse=True)
    return [h.instrument_id for h in hits]


def _load_benchmark_curve(
    connection: duckdb.DuckDBPyConnection,
    index_id: str,
    sessions: list[date],
    initial_cash: float,
) -> list[dict[str, Any]]:
    if not sessions:
        return []
    rows = connection.execute(
        """
        SELECT trade_date, CAST(close AS DOUBLE)
        FROM index_daily_bars
        WHERE index_id = ? AND trade_date BETWEEN ? AND ?
        ORDER BY trade_date
        """,
        [index_id, sessions[0], sessions[-1]],
    ).fetchall()
    if not rows:
        return []
    base = float(rows[0][1])
    if base <= 0:
        return []
    return [
        {"trade_date": r[0].isoformat(), "equity": round(initial_cash * float(r[1]) / base, 2)}
        for r in rows
    ]


def run_strategy_comparison(
    connection: duckdb.DuckDBPyConnection,
    start_date: date,
    end_date: date,
    *,
    strategies: list[str] | None = None,
    initial_cash: Decimal = Decimal("100000"),
    max_positions: int = 3,
    benchmark_index_id: str = "000300.SH",
    costs: ExecutionCostConfig = DEFAULT_COSTS,
) -> dict[str, Any]:
    """Run selected review strategies side-by-side using ``run_backtest``."""
    chosen = [s.upper() for s in (strategies or ["A", "B", "C"]) if s.upper() in STRATEGY_META]
    if not chosen:
        raise ValueError("No valid strategies selected")

    feats = load_features(connection, start_date, end_date)
    if not feats:
        return {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "initial_cash": float(initial_cash),
            "benchmark_index_id": benchmark_index_id,
            "benchmark_curve": [],
            "results": [],
            "warnings": BIAS_WARNINGS,
        }

    by_date: dict[date, dict[str, StockFeature]] = defaultdict(dict)
    for f in feats:
        by_date[f.trade_date][f.instrument_id] = f
    sessions = sorted(by_date.keys())
    session_idx = {d: i for i, d in enumerate(sessions)}

    sector_names, sector_members = load_concept_memberships(connection)
    sector_pct_map = load_sector_daily_pct(connection, sessions[0], sessions[-1])

    # Precompute bars & daily mainlines once for all strategies
    bars_by_date: dict[date, dict[str, DailyExecutionBar]] = {
        d: {iid: _to_exec_bar(f) for iid, f in dm.items()} for d, dm in by_date.items()
    }
    mainlines_by_date: dict[date, set[str]] = {}
    if sector_members:
        for i, d in enumerate(sessions):
            win = sessions[max(0, i - 4) : i + 1]
            themes = score_themes_on_window(
                win, by_date, sector_names, sector_members, sector_pct_map
            )
            mainlines_by_date[d] = {t["sector_id"] for t in themes if t["is_mainline"]}
    else:
        for d in sessions:
            mainlines_by_date[d] = set()

    results: list[dict[str, Any]] = []
    for sid in chosen:

        def _make_callback(strategy_id: str):
            peak_close: dict[str, float] = {}
            entry_date_map: dict[str, date] = {}
            entry_cost_map: dict[str, float] = {}

            def _on_close(state: BacktestSessionState) -> list[OrderRequest]:
                d = state.trade_date
                nxt = state.next_session
                day_map = by_date.get(d, {})
                orders: list[OrderRequest] = []
                held: dict[str, int] = defaultdict(int)
                for lot in state.positions:
                    held[lot.instrument_id] += lot.quantity
                    if (
                        lot.instrument_id not in entry_date_map
                        or lot.acquired_date < entry_date_map[lot.instrument_id]
                    ):
                        entry_date_map[lot.instrument_id] = lot.acquired_date
                    entry_cost_map[lot.instrument_id] = float(lot.cost_basis_per_share)

                selling_ids: set[str] = set()
                for iid, qty in held.items():
                    f = day_map.get(iid)
                    if f is None:
                        continue
                    prev_peak = peak_close.get(iid, f.close)
                    peak_close[iid] = max(prev_peak, f.close)
                    hold_days = session_idx[d] - session_idx.get(
                        entry_date_map.get(iid, d), session_idx[d]
                    )
                    reason: str | None = None
                    if strategy_id == "A":
                        if f.ma10 is not None and f.close < f.ma10:
                            reason = "close_below_ma10"
                        elif hold_days >= 10:
                            reason = "max_hold_10d"
                    elif strategy_id == "B":
                        cost = entry_cost_map.get(iid, f.close)
                        if cost > 0 and (f.close / cost - 1.0) <= -0.07:
                            reason = "stop_loss_7pct"
                        elif f.limit_state not in {"limit_up", "one_word_up"}:
                            reason = "not_limit_up_exit"
                    elif strategy_id == "C":
                        if f.ma20 is not None and f.close < f.ma20:
                            reason = "close_below_ma20"
                        elif peak_close[iid] > 0 and (f.close / peak_close[iid] - 1.0) <= -0.10:
                            reason = "trailing_dd_10pct"
                    if reason:
                        selling_ids.add(iid)
                        orders.append(
                            OrderRequest(
                                instrument_id=iid,
                                trade_date=nxt,
                                side=OrderSide.SELL,
                                quantity=qty,
                                lot_size=1,
                                signal_reason=reason,
                            )
                        )

                # Clear tracking for exited names
                for iid in list(peak_close.keys()):
                    if iid not in held:
                        peak_close.pop(iid, None)
                        entry_date_map.pop(iid, None)
                        entry_cost_map.pop(iid, None)

                open_slots = max_positions - len(held)
                if open_slots > 0:
                    cands = [
                        c
                        for c in _select_candidates(
                            strategy_id, day_map, mainlines_by_date[d], sector_members
                        )
                        if c not in held and c not in selling_ids
                    ]
                    if cands:
                        budget_per_slot = state.cash / Decimal(open_slots)
                        for iid in cands[:open_slots]:
                            ref_price = Decimal(str(round(day_map[iid].close, 2)))
                            if ref_price <= 0:
                                continue
                            # Conservative 2% buffer for fees/slippage/open gap
                            raw_qty = (
                                int(
                                    (
                                        budget_per_slot
                                        * Decimal("0.98")
                                        / ref_price
                                        / Decimal("100")
                                    ).to_integral_value(rounding=ROUND_DOWN)
                                )
                                * 100
                            )
                            if raw_qty >= 100:
                                orders.append(
                                    OrderRequest(
                                        instrument_id=iid,
                                        trade_date=nxt,
                                        side=OrderSide.BUY,
                                        quantity=raw_qty,
                                        lot_size=100,
                                        signal_reason=f"strategy_{strategy_id}_entry",
                                    )
                                )
                return orders

            return _on_close

        bt = run_backtest(
            orders=(),
            sessions=sessions,
            bars_by_date=bars_by_date,
            config=BacktestConfig(initial_cash=initial_cash, execution_costs=costs),
            on_session_close=_make_callback(sid),
        )

        filled_sells = [
            t
            for t in bt.trades
            if t.result.side == OrderSide.SELL
            and t.result.filled_quantity > 0
            and t.result.realized_pnl is not None
        ]
        wins = [float(t.result.realized_pnl) for t in filled_sells if t.result.realized_pnl > 0]
        losses = [float(t.result.realized_pnl) for t in filled_sells if t.result.realized_pnl < 0]
        win_rate = round(len(wins) / len(filled_sells) * 100.0, 1) if filled_sells else None
        avg_win = (sum(wins) / len(wins)) if wins else None
        avg_loss = (abs(sum(losses)) / len(losses)) if losses else None
        pl_ratio = round(avg_win / avg_loss, 2) if (avg_win is not None and avg_loss) else None

        results.append(
            {
                **STRATEGY_META[sid],
                "metrics": {
                    "total_return_pct": float(bt.metrics.total_return_pct)
                    if bt.metrics.total_return_pct is not None
                    else None,
                    "annualized_return_pct": float(bt.metrics.annualized_return_pct)
                    if bt.metrics.annualized_return_pct is not None
                    else None,
                    "max_drawdown_pct": float(bt.metrics.max_drawdown_pct)
                    if bt.metrics.max_drawdown_pct is not None
                    else None,
                    "sharpe_ratio": float(bt.metrics.sharpe_ratio)
                    if bt.metrics.sharpe_ratio is not None
                    else None,
                    "final_equity": float(bt.metrics.final_equity)
                    if bt.metrics.final_equity is not None
                    else None,
                    "filled_orders": bt.metrics.filled_order_count,
                    "unfilled_orders": bt.metrics.unfilled_order_count,
                    "win_rate_pct": win_rate,
                    "profit_loss_ratio": pl_ratio,
                    "closed_trades": len(filled_sells),
                    "total_fees": float(bt.metrics.total_fees),
                },
                "equity_curve": [
                    {
                        "trade_date": s.trade_date.isoformat(),
                        "equity": float(s.equity) if s.equity is not None else None,
                    }
                    for s in bt.equity_curve
                ],
                "trades": [
                    {
                        "signal_date": t.signal_date.isoformat(),
                        "execution_date": t.execution_date.isoformat(),
                        "instrument_id": t.result.instrument_id,
                        "name": by_date.get(t.execution_date, {}).get(t.result.instrument_id).name
                        if by_date.get(t.execution_date, {}).get(t.result.instrument_id)
                        else t.result.instrument_id,
                        "side": t.result.side.value,
                        "status": t.result.status.value,
                        "reason": t.signal_reason or t.result.reason,
                        "quantity": t.result.filled_quantity,
                        "fill_price": float(t.result.fill_price)
                        if t.result.fill_price is not None
                        else None,
                        "realized_pnl": float(t.result.realized_pnl)
                        if t.result.realized_pnl is not None
                        else None,
                    }
                    for t in bt.trades[-100:]
                ],
            }
        )

    return {
        "start_date": sessions[0].isoformat(),
        "end_date": sessions[-1].isoformat(),
        "initial_cash": float(initial_cash),
        "benchmark_index_id": benchmark_index_id,
        "benchmark_curve": _load_benchmark_curve(
            connection, benchmark_index_id, sessions, float(initial_cash)
        ),
        "results": results,
        "warnings": BIAS_WARNINGS,
    }


def make_backtest_order(signal_date: date, order: OrderRequest) -> BacktestOrder:
    return BacktestOrder(signal_date=signal_date, order=order)
