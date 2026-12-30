"""FastAPI router for the beginner A-share daily review, monitor, and strategy compare."""

from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from agu.config import Settings
from agu.meta_store import (
    default_meta_db_path,
    finish_sync_job,
    open_meta_db,
    record_sync_job,
)
from agu.review_data import (
    _quote_trade_date,
    fetch_sina_live_concepts,
    fetch_tencent_intraday_minute,
    fetch_tencent_quotes,
    sync_limit_pools,
    sync_tencent_daily_snapshot_bars,
)
from agu.review_engine import (
    NOISE_CONCEPTS,
    ReviewDataIncompleteError,
    build_daily_review,
    classify_live_theme,
    compute_concept_trend_stats,
    evaluate_entry_conditions,
    trading_session_fraction,
)
from agu.review_strategies import run_strategy_comparison
from agu.storage import API_WRITE_LOCK, open_api_database

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


class ReviewBacktestRequest(BaseModel):
    start_date: date
    end_date: date
    strategies: list[str] = Field(
        default_factory=lambda: ["A", "B", "C"], min_length=1, max_length=3
    )
    initial_cash: float = Field(default=100000.0, gt=0)
    max_positions: int = Field(default=3, ge=1, le=10)
    benchmark_index_id: str = "000300.SH"


def _is_trading_session(now_sh: datetime, connection=None) -> bool:
    if now_sh.weekday() >= 5:
        return False
    hhmm = now_sh.hour * 100 + now_sh.minute
    in_hours = (915 <= hhmm <= 1130) or (1300 <= hhmm <= 1500)
    if not in_hours:
        return False
    if connection is not None:
        try:
            row = connection.execute(
                "SELECT is_open FROM trade_calendar WHERE exchange = 'SH' AND trade_date = ?",
                [now_sh.date()],
            ).fetchone()
            if row is not None and not bool(row[0]):
                return False
        except Exception:  # noqa: BLE001
            pass
    return True


def _non_trading_day_hint(connection, target_date: date) -> str | None:
    try:
        row = connection.execute(
            "SELECT is_open FROM trade_calendar WHERE exchange = 'SH' AND trade_date = ?",
            [target_date],
        ).fetchone()
        if row is not None and not bool(row[0]):
            latest = connection.execute(
                "SELECT MAX(trade_date) FROM daily_bars WHERE trade_date <= ?",
                [target_date],
            ).fetchone()
            latest_str = latest[0].isoformat() if latest and latest[0] else "无"
            return f"{target_date.isoformat()} 为非交易日（休市），最近可用交易日为 {latest_str}。"
    except Exception:  # noqa: BLE001
        pass
    return None


_TRADE_DATE_QUERY = Query(default=None)


def build_review_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/review", tags=["review"])
    daily_cache: dict[tuple[str, int, str], dict[str, Any]] = {}
    trend_cache: dict[tuple[str, int, str], dict[str, dict[str, Any]]] = {}
    cache_lock = threading.Lock()
    sync_lock = threading.Lock()

    def _resolve_trade_date(connection, requested: date | None) -> date:
        if requested is not None:
            return requested
        row = connection.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        if not row or row[0] is None:
            raise ReviewDataIncompleteError(
                "数据库暂无日线数据，请先运行 .\\scripts\\Sync-ReviewData.ps1 -Backfill。"
            )
        return row[0]

    def _cache_key(connection, target_date: date) -> tuple[str, int, str]:
        bar_cnt, max_asof = connection.execute(
            "SELECT COUNT(*), MAX(source_asof) FROM daily_bars WHERE trade_date = ?",
            [target_date],
        ).fetchone()
        return (target_date.isoformat(), int(bar_cnt), "" if max_asof is None else str(max_asof))

    def _get_cached_review(connection, target_date: date) -> dict[str, Any]:
        key = _cache_key(connection, target_date)
        with cache_lock:
            if key in daily_cache:
                return daily_cache[key]
        payload = build_daily_review(connection, target_date)
        with cache_lock:
            if len(daily_cache) >= 32:
                daily_cache.clear()
            daily_cache[key] = payload
        return payload

    def _get_cached_trends(connection, target_date: date) -> dict[str, dict[str, Any]]:
        key = _cache_key(connection, target_date)
        with cache_lock:
            if key in trend_cache:
                return trend_cache[key]
        stats = compute_concept_trend_stats(connection, target_date)
        with cache_lock:
            if len(trend_cache) >= 16:
                trend_cache.clear()
            trend_cache[key] = stats
        return stats

    @router.get("/daily")
    def get_daily_review(trade_date: date | None = _TRADE_DATE_QUERY) -> dict[str, Any]:
        with open_api_database(settings) as connection:
            try:
                target = _resolve_trade_date(connection, trade_date)
                return _get_cached_review(connection, target)
            except ReviewDataIncompleteError as exc:
                if trade_date is not None:
                    hint = _non_trading_day_hint(connection, trade_date)
                    if hint:
                        raise HTTPException(status_code=409, detail=hint) from exc
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/backtest")
    def post_review_backtest(request: ReviewBacktestRequest) -> dict[str, Any]:
        if request.end_date < request.start_date:
            raise HTTPException(status_code=400, detail="end_date must be >= start_date")
        if (request.end_date - request.start_date).days > 400:
            raise HTTPException(status_code=422, detail="backtest range cannot exceed 400 days")
        unique_strategies = list(dict.fromkeys(s.strip().upper() for s in request.strategies))
        with open_api_database(settings) as connection:
            try:
                return run_strategy_comparison(
                    connection,
                    request.start_date,
                    request.end_date,
                    strategies=unique_strategies,
                    initial_cash=Decimal(str(request.initial_cash)),
                    max_positions=request.max_positions,
                    benchmark_index_id=request.benchmark_index_id.strip().upper(),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/monitor")
    def get_monitor(trade_date: date | None = _TRADE_DATE_QUERY) -> dict[str, Any]:
        now_sh = datetime.now(UTC).astimezone(_SHANGHAI_TZ)
        with open_api_database(settings) as connection:
            try:
                target = _resolve_trade_date(connection, trade_date)
                review = _get_cached_review(connection, target)
                trend_map = _get_cached_trends(connection, target)
            except ReviewDataIncompleteError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            is_trading = _is_trading_session(now_sh, connection)

        watchlist = review.get("watchlist", [])
        ids = [item["instrument_id"] for item in watchlist]
        quote_error: str | None = None
        try:
            quotes = fetch_tencent_quotes(ids) if ids else []
        except Exception as exc:  # noqa: BLE001
            quotes = []
            quote_error = f"实时行情拉取失败: {exc}"
        quote_map = {q.instrument_id: q for q in quotes}

        quote_dates = [d for q in quotes if (d := _quote_trade_date(q.quote_time)) is not None]
        latest_quote_date = max(quote_dates) if quote_dates else None
        is_stale_quote = (
            latest_quote_date is not None and latest_quote_date <= target
        ) or not is_trading

        items: list[dict[str, Any]] = []
        for item in watchlist:
            iid = item["instrument_id"]
            q = quote_map.get(iid)
            if q is None:
                items.append(
                    {
                        **item,
                        "live": None,
                        "evaluated_conditions": [
                            {**c, "met": False} for c in item.get("entry_conditions", [])
                        ],
                        "entry_triggered": False,
                        "stop_hit": False,
                    }
                )
                continue
            evaluated, triggered, stop_hit = evaluate_entry_conditions(
                item.get("entry_conditions", []),
                price=q.price,
                open_price=q.open_price,
                prev_close=q.prev_close,
            )
            if is_stale_quote:
                triggered = False
                stop_hit = False
            open_pct = ((q.open_price / q.prev_close) - 1.0) * 100.0 if q.prev_close > 0 else None
            items.append(
                {
                    **item,
                    "live": {
                        "price": q.price,
                        "prev_close": q.prev_close,
                        "open_price": q.open_price,
                        "open_pct": round(open_pct, 2) if open_pct is not None else None,
                        "high": q.high,
                        "low": q.low,
                        "pct_change": q.pct_change,
                        "turnover_yi": (
                            round(q.turnover / 1e8, 2) if q.turnover is not None else None
                        ),
                        "turnover_rate": q.turnover_rate,
                        "float_mv": q.float_mv,
                        "quote_time": q.quote_time,
                    },
                    "evaluated_conditions": evaluated,
                    "entry_triggered": triggered,
                    "stop_hit": stop_hit,
                }
            )

        # Live intraday themes + continuity / one-day-tour classification vs prior 5d review
        live_themes: list[dict[str, Any]] = []
        prior_by_name = {t["sector_name"]: t for t in review.get("themes", [])}
        prior_mainline_names = {t["sector_name"] for t in review.get("mainlines", [])}
        theme_error: str | None = None
        try:
            raw_live = [
                b for b in fetch_sina_live_concepts() if b["sector_name"] not in NOISE_CONCEPTS
            ]
        except Exception as exc:  # noqa: BLE001
            raw_live = []
            theme_error = f"实时概念榜拉取失败: {exc}"

        session_frac = trading_session_fraction(now_sh)
        shown_names: set[str] = set()
        for b in raw_live[:8]:
            name = b["sector_name"]
            shown_names.add(name)
            prior = prior_by_name.get(name)
            prior_days = int(prior["top5_days_5d"]) if prior else 0
            was_mainline = name in prior_mainline_names
            live_themes.append(
                classify_live_theme(
                    b,
                    prior_top5_days=prior_days,
                    was_mainline=was_mainline,
                    trend=trend_map.get(name),
                    session_fraction=session_frac,
                )
            )
        # Also surface any prior mainline that fell out of top 8 today (divergence warning)
        live_by_name = {b["sector_name"]: b for b in raw_live}
        for ml in review.get("mainlines", []):
            name = ml["sector_name"]
            if name in shown_names:
                continue
            b = live_by_name.get(name)
            if b is None:
                continue
            item = classify_live_theme(
                b,
                prior_top5_days=int(ml.get("top5_days_5d", 0)),
                was_mainline=True,
                trend=trend_map.get(name),
                session_fraction=session_frac,
            )
            item["verdict"] = "主线分歧" if b["pct_change"] < 0 else "主线休整"
            item["reason"] = (
                f"前期主线今日排第 {b['live_rank']}（{b['pct_change']:+.2f}%），"
                "关注中军和空间龙是否抗跌，不接后排补跌。"
            )
            live_themes.append(item)

        return {
            "base_trade_date": target.isoformat(),
            "checked_at": now_sh.isoformat(),
            "is_trading_session": is_trading,
            "is_stale_quote": is_stale_quote,
            "latest_quote_date": latest_quote_date.isoformat() if latest_quote_date else None,
            "quote_error": quote_error,
            "theme_error": theme_error,
            "live_themes": live_themes,
            "items": items,
        }

    @router.get("/quotes")
    def get_live_quotes(instruments: str = Query(..., min_length=1)) -> dict[str, Any]:
        ids = [s.strip().upper() for s in instruments.split(",") if s.strip()]
        if not ids:
            return {"items": []}
        try:
            quotes = fetch_tencent_quotes(ids[:50])
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"获取实时行情失败: {exc}") from exc
        return {
            "items": [
                {
                    "instrument_id": q.instrument_id,
                    "name": q.name,
                    "price": q.price,
                    "prev_close": q.prev_close,
                    "pct_change": q.pct_change,
                    "turnover_yi": round(q.turnover / 1e8, 2) if q.turnover is not None else None,
                    "quote_time": q.quote_time,
                }
                for q in quotes
            ]
        }

    @router.post("/sync")
    def post_fast_daily_sync() -> dict[str, Any]:
        if not sync_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="正在同步中，请稍候完成。")
        t0 = time.perf_counter()
        meta_path = default_meta_db_path(settings.data_dir)
        job_id: str | None = None
        try:
            try:
                meta_conn = open_meta_db(meta_path)
                try:
                    job_id = record_sync_job(
                        meta_conn, job_type="fast_daily_sync", status="running"
                    ).job_id
                finally:
                    meta_conn.close()
            except Exception:  # noqa: BLE001
                job_id = None

            try:
                with API_WRITE_LOCK:
                    with open_api_database(settings) as connection:
                        snap_res = sync_tencent_daily_snapshot_bars(connection, trade_date=None)
                        resolved_date = date.fromisoformat(snap_res["trade_date"])
                        pool_saved = 0
                        pool_error: str | None = None
                        try:
                            pool_res = sync_limit_pools(connection, resolved_date)
                            pool_saved = int(pool_res.get("saved", 0))
                        except Exception as exc:  # noqa: BLE001
                            pool_error = str(exc)
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001
                if job_id is not None:
                    try:
                        meta_conn = open_meta_db(meta_path)
                        try:
                            finish_sync_job(
                                meta_conn, job_id, status="failed", error_message=str(exc)
                            )
                        finally:
                            meta_conn.close()
                    except Exception:  # noqa: BLE001
                        pass
                raise HTTPException(status_code=502, detail=f"快速同步失败: {exc}") from exc
            with cache_lock:
                daily_cache.clear()
                trend_cache.clear()
            result = {
                **snap_res,
                "limit_pool_saved": pool_saved,
                "limit_pool_error": pool_error,
                "elapsed_seconds": round(time.perf_counter() - t0, 2),
            }
            if job_id is not None:
                try:
                    meta_conn = open_meta_db(meta_path)
                    try:
                        finish_sync_job(
                            meta_conn,
                            job_id,
                            status="succeeded",
                            summary=result,
                            error_message=pool_error,
                        )
                    finally:
                        meta_conn.close()
                except Exception:  # noqa: BLE001
                    pass
            return result
        finally:
            sync_lock.release()

    @router.get("/intraday/{instrument_id}")
    def get_intraday_minute(instrument_id: str) -> dict[str, Any]:
        try:
            return fetch_tencent_intraday_minute(instrument_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"获取分时走势失败: {exc}") from exc

    return router
