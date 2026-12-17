"""Read-only market-data query endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from agu.config import Settings
from agu.market_breadth import calculate_market_breadth
from agu.storage import open_database

_CORE_TABLES = (
    "instrument_master",
    "trade_calendar",
    "daily_bars",
    "adjustment_factors",
    "data_batches",
)


class MarketDataSummaryResponse(BaseModel):
    database_path: str
    row_counts: dict[str, int]
    daily_bars_start: date | None
    daily_bars_end: date | None


class DailyBarItem(BaseModel):
    instrument_id: str
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal | None
    source: str
    source_asof: datetime | None


class DailyBarsResponse(BaseModel):
    items: list[DailyBarItem]
    count: int
    limit: int


class MarketBreadthResponse(BaseModel):
    trade_date: date
    asof: datetime
    observed_count: int
    advancers: int
    decliners: int
    unchanged: int
    missing_previous_count: int
    median_return_pct: float | None
    advance_decline_ratio: float | None
    advance_ratio_pct: float | None


def build_market_data_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/market-data", tags=["market-data"])

    @router.get("/summary", response_model=MarketDataSummaryResponse)
    def market_data_summary() -> MarketDataSummaryResponse:
        try:
            connection = open_database(settings, read_only=True)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            row_counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in _CORE_TABLES
            }
            date_range = connection.execute(
                "SELECT MIN(trade_date), MAX(trade_date) FROM daily_bars"
            ).fetchone()
            return MarketDataSummaryResponse(
                database_path=str(settings.data_dir / "agu.duckdb"),
                row_counts=row_counts,
                daily_bars_start=date_range[0],
                daily_bars_end=date_range[1],
            )
        finally:
            connection.close()

    @router.get("/daily-bars", response_model=DailyBarsResponse)
    def query_daily_bars(
        instrument_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = Query(default=500, ge=1, le=5_000),
    ) -> DailyBarsResponse:
        if start_date is not None and end_date is not None and start_date > end_date:
            raise HTTPException(status_code=422, detail="start_date must not be after end_date")
        try:
            connection = open_database(settings, read_only=True)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        try:
            sql = """
                SELECT instrument_id, trade_date, open, high, low, close, volume,
                       turnover, source, source_asof
                FROM daily_bars
                WHERE instrument_id = ?
            """
            params: list[object] = [instrument_id]
            if start_date is not None:
                sql += " AND trade_date >= ?"
                params.append(start_date)
            if end_date is not None:
                sql += " AND trade_date <= ?"
                params.append(end_date)
            sql += " ORDER BY trade_date DESC LIMIT ?"
            params.append(limit)
            rows = connection.execute(sql, params).fetchall()
            items = [
                DailyBarItem(
                    instrument_id=row[0],
                    trade_date=row[1],
                    open=row[2],
                    high=row[3],
                    low=row[4],
                    close=row[5],
                    volume=row[6],
                    turnover=row[7],
                    source=row[8],
                    source_asof=row[9],
                )
                for row in rows
            ]
            return DailyBarsResponse(items=items, count=len(items), limit=limit)
        finally:
            connection.close()

    @router.get("/breadth", response_model=MarketBreadthResponse)
    def market_breadth(
        trade_date: date,
        asof: datetime,
    ) -> MarketBreadthResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        try:
            connection = open_database(settings, read_only=True)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            result = calculate_market_breadth(connection, trade_date, asof=asof)
            ratio = result.advance_decline_ratio
            return MarketBreadthResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                observed_count=result.observed_count,
                advancers=result.advancers,
                decliners=result.decliners,
                unchanged=result.unchanged,
                missing_previous_count=result.missing_previous_count,
                median_return_pct=result.median_return_pct,
                advance_decline_ratio=ratio if ratio is None or ratio != float("inf") else None,
                advance_ratio_pct=result.advance_ratio_pct,
            )
        finally:
            connection.close()

    return router
